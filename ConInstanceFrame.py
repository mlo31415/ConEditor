from __future__ import annotations

import os
import html
import re
import shutil
import tempfile
import webbrowser
from urllib.parse import quote

from WxHelpers import wxMessageBox
import wx
import wx.grid

from GenConInstanceFrame import GenConInstanceFrame
from WxDataGrid import DataGrid, Color, IsEditable
from ConInstance import ConInstanceDatasource, ConInstanceRow, ConInstance
from ConInstanceDeltaTracker import ConInstanceDeltaTracker, UpdateFTPLog
from FTP import FTP
from Settings import Settings
from Log import Log, LogError
from HelpersPackage import WikiPagenameToWikiUrlname, ExtensionMatches, RemoveAccents, PyiResourcePath
from PDFHelpers import GetPdfPageCount, AddStdMetadata, AddPdfPageHeader
from PdfPagePicker import PdfPagePickerDialog, DEFAULT_START_URL
from WxHelpers import OnCloseHandling3, ModalDialogManager, ProgressMessage2, MessageBoxInput, SetWindowIcon


# The version of the PDF page-header + metadata spec (what _BuildPageHeader / _BuildMetadata produce). Bump
# this whenever that spec changes; every PDF whose recorded header version is below it is then "out of date"
# and a future bring-up-to-date walk will re-stamp it. Each PDF's row records the version it was stamped to
# (ConInstanceRow.HeaderVersion), set here on every stamp.
PDF_HEADER_VERSION: int=1

# The version of the con-instance-page format (what ConInstance.Upload produces from the template). Bump this
# when that changes; a bring-up-to-date walk then re-uploads every CIP (cheap -- no PDF work). A CIP's roll-up
# marker on its con-series page records the (CIP, PDF) versions it was last fully verified at.
CIP_FORMAT_VERSION: int=1


# The (CIP-format, PDF-header) versions a page made of these rows can be certified complete at -- the current
# versions only when every PDF it holds is already stamped at the current header version AND every created
# sub-page it owns already carries a current roll-up marker of its own (trusted here, not re-opened, since a
# sub-page's PDFs live on its separate page). Returns (0, 0) when it can't be certified. The caller must ensure
# the page itself was just written by current code (so its CIP format is current), and uses this only to RAISE
# a marker, never to lower one. Shared by ConInstanceDialogClass.RollupDoneVersions and the move handlers.
def _CertifyRows(rows) -> tuple[int, int]:
    for r in rows:
        if r.IsTextRow or r.IsLinkRow:
            continue
        if r.IsSubPageRow:
            if r.SiteFilename.strip() and (r.DoneCipVersion < CIP_FORMAT_VERSION or r.DonePdfVersion < PDF_HEADER_VERSION):
                return (0, 0)       # a created sub-page that is not yet certified current
        elif ExtensionMatches(r.SiteFilename, ".pdf") and r.HeaderVersion < PDF_HEADER_VERSION:
            return (0, 0)           # a PDF not yet stamped current
    return (CIP_FORMAT_VERSION, PDF_HEADER_VERSION)

# The FANAC logo stamped onto uploaded PDFs' page headers. Loaded once at startup (see main() in
# ConEditorFrame) and held here as raw image bytes; None means no logo (file missing or unreadable).
_g_headerLogo: bytes|None=None

def SetHeaderLogo(data: bytes|None) -> None:
    global _g_headerLogo
    _g_headerLogo=data


# Draws a grid cell with the system folder icon to the left of its text -- used on the Display Name cell
# of a sub-page (SP) row so it reads like a folder. Data-safe: it only changes how the cell is painted,
# never the stored value. Falls back to plain text if the icon can't be loaded.
class _SubPageCellRenderer(wx.grid.GridCellRenderer):
    _bmp=None
    @classmethod
    def _Bitmap(cls):
        if cls._bmp is None:
            cls._bmp=wx.ArtProvider.GetBitmap(wx.ART_FOLDER, wx.ART_MENU, wx.Size(16, 16))
        return cls._bmp

    def Draw(self, grid, attr, dc, rect, row, col, isSelected):
        bg=grid.GetSelectionBackground() if isSelected else attr.GetBackgroundColour()
        dc.SetBrush(wx.Brush(bg)); dc.SetPen(wx.TRANSPARENT_PEN); dc.DrawRectangle(rect)
        x=rect.x+2
        bmp=self._Bitmap()
        if bmp is not None and bmp.IsOk():
            dc.DrawBitmap(bmp, x, rect.y+(rect.height-bmp.GetHeight())//2, True)
            x+=bmp.GetWidth()+3
        dc.SetFont(attr.GetFont())
        dc.SetTextForeground(grid.GetSelectionForeground() if isSelected else attr.GetTextColour())
        dc.SetClippingRegion(rect)
        text=grid.GetCellValue(row, col)
        _, th=dc.GetTextExtent(text)
        dc.DrawText(text, x, rect.y+(rect.height-th)//2)
        dc.DestroyClippingRegion()

    def GetBestSize(self, grid, attr, dc, row, col):
        dc.SetFont(attr.GetFont())
        tw, th=dc.GetTextExtent(grid.GetCellValue(row, col))
        return wx.Size(tw+24, max(th, 18))

    def Clone(self):
        return _SubPageCellRenderer()


# Derive the document title used in the PDF header and metadata from the con-instance link text.
# Strips the file extension and expands fannish abbreviations ("PR 5" -> "Progress Report 5",
# "PB 5" -> "Program Book 5"). The con-instance page's link text itself is left unchanged.
def _CleanTitle(display_title: str) -> str:
    t=display_title.strip().removesuffix(".pdf").removesuffix(".PDF")
    # Expand the fannish abbreviations "PR"/"pr" -> "Progress Report" and "PB"/"pb" -> "Program Book".
    # Match a standalone PR/PB token (any case) whether or not a number follows and regardless of the
    # spacing: "PR 5", "PR5", "pr 5", "pr5" -> "...Report 5"; a bare "PR" -> "Progress Report".
    # The leading \b keeps it from matching inside words (e.g. "expr", "PROGRAM", "Spring").
    t=re.sub(r"\b[Pp][Rr] *(\d+)", r"Progress Report \1", t)   # PR/pr with a number (any spacing)
    t=re.sub(r"\b[Pp][Rr](?![A-Za-z0-9])", "Progress Report", t)   # bare PR/pr (no number)
    t=re.sub(r"\b[Pp][Bb] *(\d+)", r"Program Book \1", t)      # PB/pb with a number (any spacing)
    t=re.sub(r"\b[Pp][Bb](?![A-Za-z0-9])", "Program Book", t)      # bare PB/pb (no number)
    return t


#####################################################################################
# Background tint marking the row a row drag would insert above / push down (see _UpdateDragHighlight).
_DRAG_HIGHLIGHT_COLOR=wx.Colour(198, 224, 255)   # light blue, distinct from the grid's pink/decoration colors
_ROW_DRAG_THRESHOLD=5   # pixels of vertical movement before a press-inside-a-selection becomes a row drag


# Bridges files dragged from a file-explorer window onto the con-instance window to the frame's drop handler.
class _FrameFileDropTarget(wx.FileDropTarget):
    def __init__(self, frame):
        super().__init__()
        self._frame=frame
    def OnDragOver(self, x: int, y: int, defResult: int) -> int:
        self._frame._OnFileDragOver(x, y)
        return defResult
    def OnLeave(self) -> None:
        self._frame._ClearDragHighlight()
    def OnDropFiles(self, x: int, y: int, filenames: list[str]) -> bool:
        self._frame._ClearDragHighlight()
        return self._frame._OnFilesDropped(filenames, x, y)


# Whatever the user pasted as a link -- a plain URL, one missing its "https://" ("www.x.org/...",
# "fanac.org/...") or a pasted HTML link '<a href="URL">text</a>' -- returned as (the link to store, the
# link's text if it came with any). A con-instance link row holds a foreign URL verbatim (FormatLink does the
# escaping on upload), so, unlike the FanzinesEditor version this is modeled on, nothing here is rewritten
# relative to fanac.org.
def _LinkFromPaste(pasted: str) -> tuple[str, str]:
    pasted=pasted.strip()
    url, text=pasted, ""
    m=re.search(r"""href\s*=\s*(["'])(.*?)\1""", pasted, flags=re.IGNORECASE|re.DOTALL) or re.search(r"""href\s*=\s*([^\s>"']+)""", pasted, flags=re.IGNORECASE)
    if m is not None:
        url=m.groups()[-1].replace("&amp;", "&").strip()       # (In HTML, an href's "&" is written "&amp;")
        t=re.search(r"<a\b[^>]*>(.*?)</a>", pasted, flags=re.IGNORECASE|re.DOTALL)
        if t is not None:
            text=html.unescape(re.sub(r"<[^>]*>", "", t.group(1))).strip()
    if re.match(r"^(?:www\.|(?:www\.)?fanac\.org(?:[/?#]|$))", url, flags=re.IGNORECASE):
        url="https://"+url
    return url, text


# Where Replace URL's Browse button sends the web browser: the URL in the box if it has one (adding "https://"
# if it has no scheme), or, with the box empty, this con instance's own page on fanac.org.
def _BrowseTarget(url: str, pageURL: str) -> str:
    url=url.strip()
    if url == "":
        return pageURL
    if re.match(r"^https?:", url, flags=re.IGNORECASE):
        return url
    if url.startswith("//"):
        return "https:"+url
    return "https://"+url


# The Replace URL dialog:  New URL: <box> <Browse...>   <OK> <Cancel>
class _ReplaceURLDialog(wx.Dialog):
    def __init__(self, parent, url: str, pageURL: str) -> None:
        wx.Dialog.__init__(self, parent, title="Replace URL")
        self._pageURL=pageURL
        self.tURL=wx.TextCtrl(self, value=url, size=(520, -1))
        bBrowse=wx.Button(self, label="Browse...")
        bBrowse.SetToolTip("Open the URL in the box -- or, if it's empty, this con page -- in your web browser, "
                           "to find the page you want and copy its address into the box")
        bBrowse.Bind(wx.EVT_BUTTON, self.OnBrowse)
        line=wx.BoxSizer(wx.HORIZONTAL)
        line.Add(wx.StaticText(self, label="New URL:"), 0, wx.ALIGN_CENTER_VERTICAL|wx.RIGHT, 8)
        line.Add(self.tURL, 1, wx.ALIGN_CENTER_VERTICAL|wx.RIGHT, 8)
        line.Add(bBrowse, 0, wx.ALIGN_CENTER_VERTICAL)
        sizer=wx.BoxSizer(wx.VERTICAL)
        sizer.Add(line, 0, wx.EXPAND|wx.ALL, 12)
        sizer.Add(self.CreateStdDialogButtonSizer(wx.OK|wx.CANCEL), 0, wx.EXPAND|wx.LEFT|wx.RIGHT|wx.BOTTOM, 12)
        self.SetSizerAndFit(sizer)
        self.CentreOnParent()
        # Defer focus/select until the dialog is actually shown; doing it here (before ShowModal) sets focus on
        # a not-yet-visible window, which fails at the Win32 level ("SetFocus failed with error 0x57").
        wx.CallAfter(self.tURL.SetFocus)
        wx.CallAfter(self.tURL.SelectAll)

    def GetValue(self) -> str:
        return self.tURL.GetValue().strip()

    def OnBrowse(self, event) -> None:
        webbrowser.open(_BrowseTarget(self.GetValue(), self._pageURL))


class ConInstanceDialogClass(GenConInstanceFrame):

    def __init__(self, basedirFTP: str, seriesname: str, conname: str, prevconname: str= "", nextconname: str= "", Create: bool=False, pm=None,
                 is_subpage: bool=False, rootSeriesName: str="", rootConName: str=""):
        GenConInstanceFrame.__init__(self, None)
        SetWindowIcon(self, PyiResourcePath("ConEditor.ico"))

        # Sub-page support. When this dialog is editing a sub-page (SP) rather than a con instance, it
        # carries the identity of the owning con (the "root CIP") so the generated page can link back to
        # it; a CIP leaves _isSubPage False and is its own root.
        self._isSubPage=is_subpage
        self._rootSeriesName=rootSeriesName if is_subpage else seriesname
        self._rootConName=rootConName if is_subpage else conname

        self._grid: DataGrid=DataGrid(self.gRowGrid, ColorSingleCellByValue=self._DecorateSubPageCell)
        self.Datasource=ConInstanceDatasource()

        self._grid.HideRowLabels()

        # Accept PDF/image/Excel files dragged in from a file-explorer window and dropped anywhere on the window: they
        # are added exactly like "Add Files", just below the row dropped on, or at the bottom when dropped
        # anywhere else (see _OnFilesDropped). The target is on the
        # frame, so a drop over any child (grid, fields, buttons) reaches it. Keep a reference to the drop target
        # so the Python object isn't garbage-collected out from under the C++ side.
        self._fileDropTarget=_FrameFileDropTarget(self)
        self.SetDropTarget(self._fileDropTarget)
        self._dragHighlightRow=None     # the grid row currently tinted to show a row-drag target, or None

        # Drag rows up/down to reorder them (alongside the arrow-key reorder). Two entry points: a drag that
        # starts on an UNSELECTED row fires EVT_GRID_CELL_BEGIN_DRAG (EnableDragCell) and moves that one row;
        # a drag that starts INSIDE the current selection is caught in _OnGridLeftDown -- we consume the click
        # so the grid can't collapse the selection -- and detected by a movement threshold in _OnRowDragMotion.
        # The drop target is shown with the same row highlight as the file-drop feature, and a timer
        # auto-scrolls the grid while the cursor is held near a top/bottom edge.
        self._rowDragBlock=None          # (top, bottom) of the block being actively dragged, or None
        self._armedDragBlock=None        # (top, bottom) grabbed inside a selection on left-down, pending a drag
        self._armedDragStartY=0
        self._armedDragRow=0
        self.gRowGrid.EnableDragCell(True)
        self.gRowGrid.Bind(wx.grid.EVT_GRID_CELL_BEGIN_DRAG, self._OnRowBeginDrag)
        _gw=self.gRowGrid.GetGridWindow()
        _gw.Bind(wx.EVT_LEFT_DOWN, self._OnGridLeftDown)
        _gw.Bind(wx.EVT_MOTION, self._OnRowDragMotion)
        _gw.Bind(wx.EVT_LEFT_UP, self._OnRowDragEnd)
        self._dragScrollTimer=wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self._OnDragScrollTick, self._dragScrollTimer)

        # The created sibling con instances in this series, as (name, datesStr, folder), set by the con-series window
        # before ShowModal; the target list for "Move to different con". Empty for sub-page dialogs.
        self.SiblingCons: list=[]
        # When a move finishes, the name of the con to open for editing next (read by the con-series window).
        self._moveToConNext: str=""

        self._FTPbasedir=basedirFTP # The root of the convention's files, e.g., "/seriesName" (for a sub-page, the parent page's full path)
        self._seriesname=seriesname # The name of the series
        self.Conname=conname        # The actual name of the con (or sub-page) directory on conpubs
        self.ConInstanceDates=""    # The con's date(s) (from its row on the con series page); used in the PDF page header. May be empty if unknown.

        self._signature=0

        # A list of changes to the file stored on the website which will need to be made upon upload.
        self.conInstanceDeltaTracker=ConInstanceDeltaTracker()

        self._returnMessage=""  # Error message if download failed
        self._uploaded=False    # Has this con instance been successfully uploaded since ut was initialized? (This is needed to generate the return value from the dialog.)
        self._downloaded=False  # Has this con instance been successfully downloaded?

        self.Datasource.SpecialTextColor=None

        self._downloaded=self.DownloadConInstancePage(pm=pm)
        # Create mode may start from an empty page only when there is no page on the server. A page that exists
        # but could not be read is never opened empty -- an upload would replace it.
        if not self._downloaded and (not Create or self._pageExists):
            self._returnMessage=f"Unable to download ConInstance page {self._FTPbasedir}/{self.Conname}/index.html"
            return

        #  Override any existing prev/next with the current prev/next
        self.PrevConInstanceName=prevconname
        self.NextConInstanceName=nextconname

        # The "bring up to date" progress controller, when this dialog is being driven by one of the bring-up-to-date
        # walks (set by _WalkSeriesPdfs on each con dialog it opens). None in all ordinary editing. See
        # BringUpToDateProgress; the walk uses it to log each PDF, update the remaining counts, and honor Pause/Quit.
        self._bringCtl=None
        self.SetEscapeId(wx.ID_CANCEL)

        # A sub-page has no Convention name or Fancyclopedia URL of its own to edit -- both are derived
        # from the con instance it descends from -- so hide those two rows. Hide through the containing
        # sizer so the (now fully empty) grid rows collapse rather than leaving a gap.
        if self._isSubPage:
            for ctrl in (self.m_staticText1, self.tConInstanceName, self.m_staticText11, self.tConInstanceFancyURL):
                sizer=ctrl.GetContainingSizer()
                if sizer is not None:
                    sizer.Hide(ctrl)
                else:
                    ctrl.Hide()
            self.Layout()

        # The Fancyclopedia URL is derived from the con name on upload, so the box is display-only; a typed
        # value would be ignored. Make it read-only.
        self.tConInstanceFancyURL.SetEditable(False)
        # The con name is the name of the con's server folder, and the page always uploads to that folder. A
        # typed name would only rename the series-page row (and the PDF headers), leaving its link pointing at
        # a folder that does not exist. Renaming is done with Rename on the con series page, so make it read-only.
        self.tConInstanceName.SetEditable(False)

        self.MarkAsSaved()
        # Log("ConInstanceDialogClass.__init__(): About to refresh window.")
        self.RefreshWindow()
        # Log("ConInstanceDialogClass.__init__(): Window refreshed.")



    @property
    def Datasource(self) -> ConInstanceDatasource:
        return self._Datasource
    @Datasource.setter
    def Datasource(self, val: ConInstanceDatasource):
        self._Datasource=val
        self._grid.Datasource=val


    # ----------------------------------------------
    # Used to determine if anything has been updated
    def __hash__(self) -> int:
        stuff=self.ConInstanceName.strip()+self.ConInstanceTopText.strip()+self.ConInstanceFancyURL.strip()+self.Credits.strip()
        return hash(stuff)+self.Datasource.Signature()
    def Signature(self) -> int:
        return self.__hash__()

    def MarkAsSaved(self) -> None:
        self._signature=self.Signature()


    def NeedsSaving(self) -> bool:
        return self._signature != self.Signature()

    def UpdateNeedsSavingFlag(self) -> None:
        s=self.Title.removesuffix(" *")     # Remove existing Needs Saving marker, if any
        if self.NeedsSaving():
            s=s+" *"
        self.Title=s


    # ----------------------------------------------
    @property
    def Uploaded(self) -> bool:
        return self._uploaded
    @Uploaded.setter
    def Uploaded(self, val: bool) -> None:
        self._uploaded=val

    # ----------------------------------------------
    @property
    def ConInstanceTopText(self) -> str:
        return self.topText.GetValue()

    @ConInstanceTopText.setter
    def ConInstanceTopText(self, val: str) -> None:
        self.topText.SetValue(val)

    # ----------------------------------------------
    @property
    def ConInstanceName(self) -> str:
        return self.tConInstanceName.GetValue()

    @ConInstanceName.setter
    def ConInstanceName(self, val: str) -> None:
        if val != self.tConInstanceName.GetValue():
            self.tConInstanceName.SetValue(val)

    # ----------------------------------------------
    @property
    def Conname(self) -> str:
        return self._conlink.strip()
    @Conname.setter
    def Conname(self, val: str) -> None:
        self._conlink=val

    # ----------------------------------------------
    @property
    def ReturnMessage(self) -> str:
        return self._returnMessage.strip()

    # ----------------------------------------------
    @property
    def Credits(self) -> str:
        return self.tCredits.GetValue()

    @Credits.setter
    def Credits(self, val: str) -> None:
        if val != self.tCredits.GetValue():
            self.tCredits.SetValue(val)

    # ----------------------------------------------
    @property
    def ConInstanceFancyURL(self) -> str:
        return self.tConInstanceFancyURL.GetValue()

    @ConInstanceFancyURL.setter
    def ConInstanceFancyURL(self, val: str) -> None:
        if val != self.tConInstanceFancyURL.GetValue():
            self.tConInstanceFancyURL.SetValue(val)

    # ----------------------------------------------
    def OnAddFilesButton(self, event):
        self.AddFiles(self._seriesname)

    # ------------------
    # Replace an existing file without changing anything else
    # The user must have clicked on column 0 in a row which contains files
    def OnPopupUpdateFile(self, event):
        self.AddFiles(self._seriesname, replacerow=self._grid.clickedRow)

    # ------------------
    def AddFiles(self, seriesname: str, replacerow: int|None = None) -> None:
        # Call the File Open dialog to get a con series HTML file
        if replacerow is None:
            dlg=wx.FileDialog (None, "Select files to upload", ".", "", "*.*", style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST | wx.FD_MULTIPLE | wx.FD_CHANGE_DIR)
        else:
            dlg=wx.FileDialog (None, "Select a replacement file to upload", ".", "", "*.*", style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST | wx.FD_CHANGE_DIR)

        # Do we have a last directory?
        directory=Settings().Get("Last FileDialog directory")
        if directory is not None:
            directory=os.path.normpath(directory)
            while directory:
                if os.path.exists(directory) and os.path.isdir(directory):
                    dlg.SetDirectory(directory)
                    break
                directory, _=os.path.split(directory)

        if dlg.ShowModal() == wx.ID_CANCEL:
            Settings().Put("Last FileDialog directory", dlg.GetDirectory())
            dlg.Destroy()
            return

        Settings().Put("Last FileDialog directory", dlg.GetDirectory())

        for fn in dlg.GetFilenames():
            if len(fn) ==0:
                continue

            # Turn the file name into a more useful display title (strip a leading year/series/con prefix).
            dname=self._DisplayTitleFromFilename(fn, seriesname)

            if replacerow is None:
                conf: ConInstanceRow=ConInstanceRow()       # This is a new row
            else:
                conf: ConInstanceRow=self.Datasource.Rows[replacerow]       # Update an existing row

            # The new file's properties always update. The Site Name and Display Name are the file's
            # identity on the server, so they are set only when adding a brand-new row: a replace keeps
            # the existing names and swaps only the file behind them.
            conf.SourceFilename=fn
            conf.SourcePathname=str(os.path.join(dlg.GetDirectory(), fn))
            conf.Pages=GetPdfPageCount(conf.SourcePathname)
            conf.Size=os.path.getsize(conf.SourcePathname)/(1024**2)
            if ExtensionMatches(conf.SourcePathname, ".pdf"):
                conf.HeaderVersion=PDF_HEADER_VERSION       # this file will be stamped at the current version on upload

            if replacerow is None:
                conf.SiteFilename=dname
                conf.DisplayTitle=dname     # Note that we only update the name for a new row.
                self.conInstanceDeltaTracker.Add(conf)
                self.Datasource.Rows.append(conf)
            else:
                self.conInstanceDeltaTracker.Replace(conf, conf.SiteFilename)

        dlg.Destroy()
        self.RefreshWindow()
        return

    # ----------------------------------------------
    # Turn a source file name into a display title by stripping a leading "<year> <series> <num>" and/or
    # "<year> <con>" prefix (the historical Add-Files behavior). Accepts a bare name or a full path.
    def _DisplayTitleFromFilename(self, filename: str, seriesname: str) -> str:
        _, dname=os.path.split(filename)
        # Strip a leading "<year> <series> <num>" prefix. The con number is optional and must be a WHOLE
        # whitespace-delimited token: otherwise [IVXL]+ (case-insensitive) eats the start of the following
        # word -- e.g. the "Vi" of "Worldcon Video Program". The names are literal text, so re.escape() them.
        m=re.match(r"\s*[0-9]{0,4}\s*"+re.escape(seriesname)+r"(?:\s+('?[0-9]+|[IVXL]+))?\s+(.+)$", dname, flags=re.IGNORECASE)
        if m is not None and len(m.groups()) == 2:
            dname=m.groups()[1]
        m=re.match(r"\s*[0-9]{0,4}\s*"+re.escape(self.Conname)+r"\s*(.*)$", dname, flags=re.IGNORECASE)
        if m is not None and len(m.groups()) == 1:
            dname=m.groups()[0]
        return dname

    # ----------------------------------------------
    # A file (or files) was dragged from a file-explorer window onto the window. Add the PDF/image/Excel files
    # exactly as "Add Files" does, as new rows in the order dropped: just below the row dropped on, or at the
    # bottom if dropped anywhere else (x, y are frame client coordinates; None means "at the bottom").
    # Non-file or unsupported items are skipped. Returns True if anything was added.
    _DROP_EXTS=(".pdf", ".jpg", ".jpeg", ".png", ".gif", ".xlsx", ".xls")

    # The row index dropped files are inserted at: just below the grid row under frame point (x, y), or the end
    # of the list when the point is not over a row (below the last row, or off the grid altogether).
    def _FileDropInsertIndex(self, x: int|None, y: int|None) -> int:
        end=self.Datasource.NumRows
        if x is None or y is None:
            return end
        gw=self.gRowGrid.GetGridWindow()
        pt=gw.ScreenToClient(self.ClientToScreen(wx.Point(x, y)))
        if not wx.Rect(gw.GetClientSize()).Contains(pt):
            return end
        _, uy=self.gRowGrid.CalcUnscrolledPosition(pt.x, pt.y)
        row=self.gRowGrid.YToRow(uy)
        if row == wx.NOT_FOUND or not 0 <= row < end:
            return end
        return row+1

    def _OnFilesDropped(self, filenames: list[str], x: int|None=None, y: int|None=None) -> bool:
        try:
            accepted=[f for f in filenames if os.path.isfile(f) and os.path.splitext(f)[1].lower() in self._DROP_EXTS]
            skipped=[f for f in filenames if f not in accepted]
            if not accepted:
                if filenames:
                    wx.MessageBox("None of the dropped items is a file ConEditor can add (PDF, JPG, PNG, GIF, Excel).",
                                  "Nothing added", wx.OK | wx.ICON_INFORMATION)
                return False

            ins=self._FileDropInsertIndex(x, y)
            for path in accepted:
                conf=ConInstanceRow()
                conf.SourceFilename=os.path.basename(path)
                conf.SourcePathname=path
                conf.Pages=GetPdfPageCount(path)
                conf.Size=os.path.getsize(path)/(1024**2)
                if ExtensionMatches(path, ".pdf"):
                    conf.HeaderVersion=PDF_HEADER_VERSION   # this file will be stamped at the current version on upload
                dname=self._DisplayTitleFromFilename(path, self._seriesname)
                conf.SiteFilename=dname
                conf.DisplayTitle=dname
                self.conInstanceDeltaTracker.Add(conf)
                self.Datasource.Rows.insert(ins, conf)
                ins+=1

            self.RefreshWindow()
            self.gRowGrid.ForceRefresh()
            if skipped:
                wx.MessageBox(f"Added {len(accepted)} file(s). Skipped (not PDF/JPG/PNG/GIF):\n" +
                              "\n".join(os.path.basename(s) for s in skipped), "Some files skipped", wx.OK | wx.ICON_INFORMATION)
            return True
        except Exception as e:
            import traceback
            LogError(f"_OnFilesDropped: failed to add dropped files: {e}\n{traceback.format_exc()}")
            return False

    # ----------------------------------------------
    # During a row drag, tint the row the dragged rows would be inserted ABOVE (it and everything below
    # get pushed down) so the user sees the target.
    # Only repaints when the hovered row changes (OnDragOver fires continuously). Cosmetic only -- it touches
    # cell background color, never data; _ClearDragHighlight restores the row's proper colors.
    def _UpdateDragHighlight(self, x: int, y: int) -> None:
        try:
            _, uy=self.gRowGrid.CalcUnscrolledPosition(x, y)
            row=self.gRowGrid.YToRow(uy)
            if row == wx.NOT_FOUND:                  # past the last row -> the files land below the last row
                row=self.Datasource.NumRows-1
            self._SetDragHighlightRow(row)
        except Exception:
            pass    # a hover hint is never worth disrupting the drag

    # While files are dragged in from Explorer, tint the row they would land just BELOW (the last row when
    # they would be appended). x, y are frame client coordinates.
    def _OnFileDragOver(self, x: int, y: int) -> None:
        try:
            self._SetDragHighlightRow(self._FileDropInsertIndex(x, y)-1)
        except Exception:
            pass    # a hover hint is never worth disrupting the drag

    # Tint grid row `row` as the drag target (a row outside the grid just clears the tint).
    def _SetDragHighlightRow(self, row: int) -> None:
        if row == self._dragHighlightRow:
            return
        self._ClearDragHighlight()               # reset the previously-tinted row
        if 0 <= row < self.Datasource.NumRows:
            for col in range(self.gRowGrid.GetNumberCols()):
                self._grid.SetCellBackgroundColor(row, col, _DRAG_HIGHLIGHT_COLOR)
            self.gRowGrid.ForceRefresh()
            self._dragHighlightRow=row

    # ----------------------------------------------
    # Remove the drag hover tint, restoring the row's normal colors.
    def _ClearDragHighlight(self) -> None:
        r=self._dragHighlightRow
        self._dragHighlightRow=None
        if r is not None and 0 <= r < self.Datasource.NumRows:
            self._grid.RefreshWxGridFromDatasource(StartRow=r, EndRow=r)
            self.gRowGrid.ForceRefresh()

    # ----------------------------------------------
    # ----- Drag rows up/down to reorder them -----
    # Left-down: if it lands INSIDE the current selection, grab the block to drag -- consume the event so the
    # grid can't collapse the selection, and arm a drag that _OnRowDragMotion starts once the mouse moves.
    # Otherwise let the grid select normally (a drag on an unselected row starts via begin-drag = one row).
    def _OnGridLeftDown(self, event) -> None:
        self._armedDragBlock=None
        try:
            _, uy=self.gRowGrid.CalcUnscrolledPosition(*event.GetPosition())
            row=self.gRowGrid.YToRow(uy)
            if row >= 0 and self._grid.HasSelection():
                top, _l, bottom, _r=self._grid.LocateSelection()
                if top <= row <= bottom:
                    self._armedDragBlock=(top, bottom)
                    self._armedDragStartY=uy
                    self._armedDragRow=row
                    return          # consumed: selection preserved, no rubber-band, no begin-drag
        except Exception:
            self._armedDragBlock=None
        event.Skip()

    # begin-drag fires only for a drag started on a row NOT in the selection (its left-down was Skipped, so the
    # grid selected that single row) -> drag just that row.
    def _OnRowBeginDrag(self, event) -> None:
        startRow=event.GetRow()
        if 0 <= startRow < self.Datasource.NumRows:
            self._StartRowDrag((startRow, startRow))

    def _StartRowDrag(self, block) -> None:
        self._rowDragBlock=block
        self._grid.SelectRows(block[0], block[1])
        self._dragScrollTimer.Start(60)     # auto-scroll while the cursor is held near a top/bottom edge

    def _EndRowDrag(self) -> None:
        self._rowDragBlock=None
        self._dragScrollTimer.Stop()
        self._ClearDragHighlight()

    # While dragging (or while armed and awaiting the movement threshold), mark the row the block would be
    # inserted ABOVE. We own these events (no Skip) so the grid does not rubber-band-select.
    def _OnRowDragMotion(self, event) -> None:
        if self._rowDragBlock is not None:
            if not event.LeftIsDown():      # button released off the grid -> abandon the move
                self._EndRowDrag()
                event.Skip()
                return
            self._UpdateDragHighlight(*event.GetPosition())
            return
        if self._armedDragBlock is not None and event.LeftIsDown():
            _, uy=self.gRowGrid.CalcUnscrolledPosition(*event.GetPosition())
            if abs(uy-self._armedDragStartY) > _ROW_DRAG_THRESHOLD:
                block=self._armedDragBlock
                self._armedDragBlock=None
                self._StartRowDrag(block)
                self._UpdateDragHighlight(*event.GetPosition())
            return          # consumed the down -> own these events even before the threshold
        event.Skip()

    # Drop: move the block just ABOVE the row under the cursor (append at the end past the last row).
    def _OnRowDragEnd(self, event) -> None:
        armed=self._armedDragBlock is not None
        self._armedDragBlock=None
        block=self._rowDragBlock
        if block is None:
            if not armed:                   # not our gesture
                event.Skip()
            else:                           # pressed inside the selection but never dragged -> a plain click:
                self._grid.SelectRows(self._armedDragRow, self._armedDragRow)    # collapse to that row (Explorer-style)
            return
        self._EndRowDrag()
        try:
            top, bottom=block
            count=bottom-top+1
            _, uy=self.gRowGrid.CalcUnscrolledPosition(*event.GetPosition())
            row=self.gRowGrid.YToRow(uy)
            ins=self.Datasource.NumRows if row == wx.NOT_FOUND else row      # the block lands ABOVE this row
            if top <= ins <= bottom+1:
                return          # dropped onto (or right below) the block itself -> no move
            newrow=ins if ins < top else ins-count                          # account for the removed block
            if newrow != top:
                self._grid.MoveRows(top, count, newrow)
                self.RefreshWindow()
                self._grid.SelectRows(newrow, newrow+count-1)               # keep the moved block selected
                self.gRowGrid.ForceRefresh()
        except Exception as e:
            import traceback
            LogError(f"_OnRowDragEnd: row move failed: {e}\n{traceback.format_exc()}")

    # While a row drag hovers near the top/bottom edge, scroll the grid so off-screen rows become reachable.
    # Motion events stop firing when the cursor is held still, so a timer drives the scrolling.
    def _OnDragScrollTick(self, event) -> None:
        if self._rowDragBlock is None:
            self._dragScrollTimer.Stop()
            return
        gw=self.gRowGrid.GetGridWindow()
        pt=gw.ScreenToClient(wx.GetMousePosition())
        h=gw.GetClientSize().height
        if pt.y < 24:
            self.gRowGrid.ScrollLines(-1)
        elif pt.y > h-24:
            self.gRowGrid.ScrollLines(1)
        else:
            return
        self._UpdateDragHighlight(pt.x, pt.y)   # re-evaluate the target row after the scroll

    # ----------------------------------------------
    def OnUploadConInstance(self, event):
        self.Uploaded=self.UploadConInstancePage()      # MarkAsSaved() runs inside on a successful upload
        self.RefreshWindow()

    # ----------------------------------------------
    def OnClose(self, event):
        choice=OnCloseHandling3(event, self.NeedsSaving(), "This file list has been changed but not yet uploaded.")
        if choice == "cancel":
            return
        if choice == "upload":
            self.Uploaded=self.UploadConInstancePage()
            if not self.Uploaded:
                return                      # upload failed -- keep the window open so the changes aren't lost

        self.EndModal(wx.ID_OK if self.Uploaded else wx.ID_CANCEL)

    # ----------------------------------------------
    # With V7 of the ConInstance file format we added page counts for PDFs.  Existing entries lack page counts.
    # Run through the list of files, and for each PDF see if it is missing a page count.
    # If it is, see if the file is locally available.
    # If it is, check the page count and add it to the table.
    def FillInMissingPDFPageCounts(self):
        for i, row in enumerate(self.Datasource.Rows):
            if not row.IsTextRow and not row.IsLinkRow:
                if row.Pages == 0:
                    if ExtensionMatches(row.SourcePathname, ".pdf"):
                        if os.path.exists(row.SourcePathname):
                            row.Pages=GetPdfPageCount(row.SourcePathname)
                            self.Datasource.Rows[i]=row


    def UploadConInstancePage(self, pm: ProgressMessage2=None, UploadFiles: bool=True) -> bool:
        if pm is not None:
           pm.Update(f"Updating {self.Conname}/index.html")

        # Delete any trailing empty rows.
        # Empty rows anywhere are as error, but we only silently drop trailing blank rows. Note that a blank text row is not an empty row.
        # Find the last non-blank row.
        last=None
        for i, row in enumerate(self.Datasource.Rows):
            if len((row.SourceFilename+row.SiteFilename+row.DisplayTitle+row.Notes).strip()) > 0:
                last=i
        # Delete the row or rows following it
        if last is not None and last < self.Datasource.NumRows-1:
            del self.Datasource.Rows[last+1:]

        # Check to see if the data is valid
        error=False
        for i, row in enumerate(self.Datasource.Rows):
            # Valid data requires
            #   If a text row, that some text exists
            #   If an external link row, that text and a properly formed URL exists (but does not check to see target exists)
            #   For a file, that there is an entry in the "Source File Name", "Site Name", and "Display Name" columns
            if row.IsTextRow:
                if len((row.SourceFilename+row.SiteFilename+row.DisplayTitle+row.Notes).strip()) == 0:
                    error=True
                    Log(f"Missing information in row {i}  {row}")
                    for j in range(self._grid.NumCols):
                        self._grid.SetCellBackgroundColor(i, j, Color.Pink)
            elif row.IsSubPageRow:
                # A sub-page row needs only a Display Name. An empty Site Name means it has not been
                # created/entered yet (unlinked) -- allowed, exactly like an unlinked con row on a
                # ConSeries page; it renders as plain text until the user double-clicks to create it.
                if len(row.DisplayTitle.strip()) == 0:
                    error=True
                    Log(f"Missing display name in sub-page row {i}  {row}")
                    for j in range(self._grid.NumCols):
                        self._grid.SetCellBackgroundColor(i, j, Color.Pink)
            else:   # Ordinary file rows and external link rows
                if len(row.SiteFilename.strip()) == 0 or len(row.DisplayTitle.strip()) == 0:
                    error=True
                    Log(f"Missing sitename, or display name in row {i}  {row}")
                    for j in range(self._grid.NumCols):
                        self._grid.SetCellBackgroundColor(i, j, Color.Pink)
        if error:
            self._grid.Grid.ForceRefresh()
            wx.MessageBox("Malformed row found")
            return False

        # If there are missing page counts for pdfs, try to get them. (This can eventually be eliminated as there will be no pre-V7 files on the server.)
        self.FillInMissingPDFPageCounts()

        if pm is None:
            with ModalDialogManager(ProgressMessage2, f"Uploading /{self._seriesname}/{self.Conname}/index.html", parent=self) as pm:
                return self.DoConInstanceUpload(pm, UploadFiles=UploadFiles)

        pm.Update(f"Uploading /{self._seriesname}/{self.Conname}/index.html")
        return self.DoConInstanceUpload(pm, UploadFiles=UploadFiles)



    def DoConInstanceUpload(self, pm: ProgressMessage2=None, UploadFiles: bool=True) -> bool:
        if pm is not None:
            Log(f"DoCIPUpload: Preparing {self.Conname} to be uploaded")
            pm.Update(f"Preparing {self.Conname} to be uploaded")


        ci=ConInstance(self._FTPbasedir, self._seriesname, self.Conname)

        pm.Update(f"{self._FTPbasedir}/{self.Conname}/index.html downloaded")

        ci.Toptext=self.topText.GetValue()
        ci.Credits=self.tCredits.GetValue()
        ci.PrevConInstanceName=self.PrevConInstanceName
        ci.NextConInstanceName=self.NextConInstanceName
        ci.ConInstanceRows=self._Datasource.Rows
        ci.IsSubPage=self._isSubPage
        ci.RootSeriesName=self._rootSeriesName
        ci.RootConName=self._rootConName

        # The con instance is uploaded to a folder named for the full con name, so that index.html, the
        # uploaded files, the con's download, and the series-page link all agree. A colon in the name (e.g.
        # "Swancon 2004: Chronopolis") is kept as part of the folder name -- it is not truncated, because
        # truncating only the index.html folder left the files and the series-page link pointing elsewhere.
        conname=self.Conname

        # Create the server folder for any sub-page that was added but never entered, so "add a sub-page +
        # upload" makes it a real sub-page instead of a placeholder. Done before writing index.html so the
        # newly-created sub-pages render as folder links rather than plain text.
        self._CreatePendingSubPages(conname, pm)

        if not ci.Upload(conname):
            return False

        if UploadFiles:
            if not self.UploadConInstanceFiles(pm):
                # index.html is up, but some file operations failed and are still queued. Report failure and
                # leave the page marked as unsaved, so the dialog stays open and the next Upload retries them.
                if pm is not None:
                    pm.Update(f"Uploaded /{self._seriesname}/{self.Conname}/index.html, but some file operations failed", delay=0.5)
                return False

        if pm is not None:
            pm.Update(f"Upload succeeded: /{self._seriesname}/{self.Conname}/index.html", delay=0.5)

        # The con instance is now saved to the server, so snapshot the current state as "saved".
        self.MarkAsSaved()
        return True


    # ------------------
    # Create the server folder for any sub-page row that was added but never entered/created. Mirrors what
    # _EnterSubPage does on the first double-click (seed the sub-page's top text from the row's Notes, upload
    # an empty index.html), and marks the row created (sets SiteFilename) so the parent page renders it as a
    # folder link. Best-effort: a failure is logged and the row is left as an uncreated placeholder.
    def _CreatePendingSubPages(self, conname: str, pm: ProgressMessage2=None) -> None:
        parentpath=f"{self._FTPbasedir}/{conname}"   # sub-pages live under this page's directory
        for r in self.Datasource.Rows:
            if not r.IsSubPageRow or r.SiteFilename.strip():
                continue
            spname=r.DisplayTitle.strip()
            if spname == "":
                continue
            folder=RemoveAccents(spname)
            # If a sub-page folder of this name already exists on the server (a name collision, a reused name,
            # or a row whose SiteFilename was lost), adopt it rather than overwriting its page with a blank one.
            if FTP().FileExists(f"{parentpath}/{folder}/index.html"):
                r.SiteFilename=folder
                continue
            if pm is not None:
                pm.Update(f"Creating sub-page '{spname}'")
            sp=ConInstance(parentpath, self._seriesname, folder)
            sp.IsSubPage=True
            sp.RootSeriesName=self._rootSeriesName
            sp.RootConName=self._rootConName
            sp.Toptext=r.Notes      # one-time seed from the row's Notes; independent thereafter
            sp.Credits=""
            sp.ConInstanceRows=[]
            if sp.Upload(folder):
                r.SiteFilename=folder    # now created -> the parent page renders it as a folder link
            else:
                LogError(f"_CreatePendingSubPages: could not create sub-page '{spname}' under {parentpath}")


    # Build the PDF page-header format string and substitution items from real con-instance data.
    # See AddPdfPageHeader for the format/items conventions: a URL item is rendered as a hyperlink
    # whose display text is the immediately-following item; other items are plain text.
    #   * the con instance name -- linked to the con instance page
    #   * the item's title       -- plain text
    #   * the con's date(s)      -- plain text, in parentheses; omitted if unknown
    #   * "fanac.org/conpubs"    -- linked to the conpubs root
    # The con name to stamp into a PDF's header and metadata. A sub-page has no con name of its own (the
    # name box is hidden and blank), so its PDFs are attributed to the con instance it descends from --
    # otherwise the header/metadata con name would come out blank. For a con instance this is just its name.
    def _ConNameForPdf(self) -> str:
        return self.ConInstanceName.strip() or self._rootConName.strip()

    def _BuildPageHeader(self, item_title: str) -> tuple[str, list]:
        # Build the page's conpubs URL from its full server path so it is correct for a sub-page too
        # (for a con instance this is just /conpubs/{series}/{con}/).
        segs=[s for s in self._FTPbasedir.split("/") if s]+[self.Conname]
        instance_url="https://www.fanac.org/conpubs/"+"/".join(quote(s, safe='') for s in segs)+"/"
        items=[instance_url, self._ConNameForPdf(), item_title]
        if self.ConInstanceDates.strip():
            fmt="{}: {} ({})  --  from {}"
            items.append(self.ConInstanceDates.strip())
        else:
            fmt="{}: {}  --  from {}"
        items+=["https://www.fanac.org/conpubs/", "fanac.org/conpubs"]
        return fmt, items


    # Return True if `row` falls in a "Newsletter" section of the con-instance table -- i.e. the
    # nearest preceding header (text) row is titled "Newsletter".
    def _IsInNewsletterSection(self, row) -> bool:
        rows=self.Datasource.Rows
        idx=next((i for i, x in enumerate(rows) if x is row), -1)
        if idx < 0:
            return False
        for i in range(idx-1, -1, -1):
            if rows[i].IsTextRow:
                return rows[i].DisplayTitle.strip().lower() == "newsletter"
        return False


    # Build the standard PDF document metadata from real con-instance data.
    # For an issue in a "Newsletter" section whose own title doesn't already mention "newsletter",
    # add "Newsletter" as an extra metadata keyword (the title and the page header are left unchanged).
    def _BuildMetadata(self, CleanTitle: str, is_newsletter: bool=False) -> dict:
        conname=self._ConNameForPdf()
        keywords=[self._seriesname, conname, CleanTitle]
        if is_newsletter and "newsletter" not in CleanTitle.lower():
            keywords.append("Newsletter")
        keywords+=["fanac.org", "fan history", "science fiction convention"]
        return dict(title=f'{conname}: {CleanTitle}',
                    author=self.Credits,
                    subject=f'Science fiction convention; {self._seriesname}; {conname}; fan history; fanac.org',
                    keywords=", ".join(filter(None, keywords)))


    def _UploadPdfWithHeaderAndMetadata(self, src_path: str, site_name: str, metadata: dict,
                                        add_header: bool=True, header_format: str="", header_items: list=None) -> bool:
        """
        For PDF files: copy to a temp file, apply metadata and (optionally) page header to the
        copy, upload the copy, then delete it — leaving the original on disk untouched.
        For non-PDF files: upload the original directly.
        Returns True on success.
        """
        if not ExtensionMatches(src_path, ".pdf"):
            return FTP().PutFile(src_path, site_name)

        tmp_fd, tmp_path=tempfile.mkstemp(suffix=".pdf")
        os.close(tmp_fd)
        shutil.copy2(src_path, tmp_path)
        try:
            self._StampPdf(tmp_path, site_name, metadata, add_header, header_format, header_items)
            return FTP().PutFile(tmp_path, site_name)
        finally:
            try:
                os.remove(tmp_path)
            except Exception as e:
                Log(f"Could not delete temp file '{tmp_path}': {e}", isError=True)


    # Apply the metadata and (optionally) the page header, in place, to a COPY of a PDF that is about to be
    # uploaded. Shared by the upload and by View PDF's preview of a not-yet-uploaded file, so the preview
    # shows exactly what the upload will send.
    def _StampPdf(self, path: str, site_name: str, metadata: dict, add_header: bool, header_format: str, header_items: list|None) -> None:
        AddStdMetadata(path, **metadata)
        if add_header:
            try:
                AddPdfPageHeader(path, header_format, header_items, logo=_g_headerLogo)
            except Exception as e:
                msg=f"Failed to add page header to '{site_name}':\n{e}"
                LogError(msg)
                wx.MessageBox(msg, "Page Header Error", wx.OK|wx.ICON_WARNING)


    # Carry out the queued file operations (adds, renames, deletes, replacements). Returns True only if all of
    # them succeeded; the ones that failed stay queued, so the next upload tries them again.
    def UploadConInstanceFiles(self, pm) -> bool:
        wd=f"{self._FTPbasedir}/{self.Conname}"   # the page's full server dir (handles sub-pages too)
        if not FTP().CWD(wd):
            msg=f"Could not change to server directory {wd} — file upload aborted."
            LogError(msg)
            wx.MessageBox(msg, f"Could not access server directory {wd}\nUpload failed", wx.OK|wx.ICON_ERROR)
            return False

        # Check once whether PyMuPDF is available for page headers.
        fitz_available=True
        try:
            import fitz as _fitz_check  # noqa: F401
        except ImportError:
            fitz_available=False
            wx.MessageBox(
                "PyMuPDF is not installed — PDF page headers will be skipped for this upload.\n\n"
                "To install it, open a command prompt in the ConEditor folder and run:\n\n"
                "    .venv\\Scripts\\pip install pymupdf\n\n"
                "Then restart ConEditor.",
                "PyMuPDF not installed", wx.OK|wx.ICON_WARNING)

        failures: list[str]=[]
        failed: list=[]     # the deltas that recorded a failure

        for delta in self.conInstanceDeltaTracker.Deltas:
            nfailures=len(failures)
            # Each delta is processed independently: any unexpected error is logged and recorded as a
            # failure, but the loop continues with the remaining files rather than aborting the upload.
            try:
                if delta.Verb == "add":
                    if pm is not None:
                        pm.Update(f"Adding {delta.Con.SourcePathname} as {delta.Con.SiteFilename}")
                    Log(f"delta-ADD: {delta.Con.SourcePathname} as {delta.Con.SiteFilename}")
                    CleanTitle=_CleanTitle(delta.Con.DisplayTitle)
                    metadata=self._BuildMetadata(CleanTitle, self._IsInNewsletterSection(delta.Con))
                    header_format, header_items=self._BuildPageHeader(CleanTitle)
                    if not self._UploadPdfWithHeaderAndMetadata(delta.Con.SourcePathname, delta.Con.SiteFilename, metadata, add_header=fitz_available, header_format=header_format, header_items=header_items):
                        msg=f"Failed to upload '{delta.Con.SiteFilename}'"
                        LogError(msg)
                        failures.append(msg)
                        if pm is not None:
                            pm.Update(f"FAILED: could not upload {delta.Con.SiteFilename}")
                    else:
                        delta.Completed=True
                elif delta.Verb == "rename":
                    if pm is not None:
                        pm.Update(f"Renaming {delta.Oldname} to {delta.Con.SiteFilename}")
                    Log(f"delta-RENAME: {delta.Oldname} to {delta.Con.SiteFilename}")
                    if len(delta.Oldname.strip()) == 0:
                        Log("***Renaming a blank name can't be right! Ignored", isError=True)
                    elif not FTP().Rename(delta.Oldname, delta.Con.SiteFilename):
                        msg=f"Failed to rename '{delta.Oldname}' to '{delta.Con.SiteFilename}'"
                        LogError(msg)
                        failures.append(msg)
                        if pm is not None:
                            pm.Update(f"FAILED: could not rename {delta.Oldname}")
                    else:
                        delta.Completed=True
                elif delta.Verb == "delete":
                    # A sub-page row's SiteFilename is a *directory*, not a file, so DeleteFile would fail
                    # spuriously. Treat it like a text/link row: removing the row just drops the sub-page from
                    # this page's listing; its folder is left on the server (remove it by hand if really wanted).
                    if not delta.Con.IsTextRow and not delta.Con.IsLinkRow and not delta.Con.IsSubPageRow:
                        # If a rename was pending for this row when it was deleted, the server file is still at
                        # its original name (delta.Oldname); otherwise delete the row's current SiteFilename.
                        target=delta.Oldname.strip() or delta.Con.SiteFilename.strip()
                        if pm is not None:
                            pm.Update(f"Deleting {target}")
                        Log(f"delta-DELETE: {target}")
                        if len(target) > 0:
                            if not FTP().DeleteFile(target):
                                msg=f"Failed to delete '{target}'"
                                LogError(msg)
                                failures.append(msg)
                                if pm is not None:
                                    pm.Update(f"FAILED: could not delete {target}")
                            else:
                                delta.Completed=True
                elif delta.Verb == "replace":
                    if pm is not None:
                        pm.Update(f"Replacing {delta.Oldname} with new/updated file")
                    Log(f"delta-REPLACE: {delta.Con.SourcePathname} <-- {delta.Oldname}")
                    Log(f"   delta-DELETE: {delta.Con.SiteFilename}")
                    delete_ok=True
                    if len(delta.Con.SiteFilename.strip()) > 0:
                        if not FTP().DeleteFile(delta.Con.SiteFilename):
                            msg=f"Failed to delete old file '{delta.Con.SiteFilename}' before replace"
                            LogError(msg)
                            failures.append(msg)
                            delete_ok=False
                    CleanTitle=_CleanTitle(delta.Con.DisplayTitle)
                    metadata=self._BuildMetadata(CleanTitle, self._IsInNewsletterSection(delta.Con))
                    Log(f"   delta-ADD: {delta.Con.SourcePathname} as {delta.Con.SiteFilename}")
                    header_format, header_items=self._BuildPageHeader(CleanTitle)
                    if not self._UploadPdfWithHeaderAndMetadata(delta.Con.SourcePathname, delta.Con.SiteFilename, metadata, add_header=fitz_available, header_format=header_format, header_items=header_items):
                        msg=f"Failed to upload replacement '{delta.Con.SiteFilename}'"
                        LogError(msg)
                        failures.append(msg)
                        if pm is not None:
                            pm.Update(f"FAILED: {delta.Con.SiteFilename}")
                    elif delete_ok:
                        delta.Completed=True
                else:
                    Log(f"delta-UNRECOGNIZED: {delta}")
            except Exception as e:
                name=delta.Con.SiteFilename or delta.Oldname or delta.Con.SourcePathname or "?"
                msg=f"Unexpected error during {delta.Verb} of '{name}': {e}"
                LogError(msg)
                failures.append(msg)
                if pm is not None:
                    pm.Update(f"FAILED: {name}")

            # Only log a delta that actually performed a server operation. A failed upload/rename/delete or a
            # no-op (e.g. a text-, link- or sub-page-row "delete", which does no FTP work) leaves Completed
            # False, so the file never reaches the update log unless it was genuinely uploaded/changed/removed.
            if delta.Completed:
                UpdateFTPLog.LogDelta(self._seriesname, self._PageBreadcrumb(), delta)
            if len(failures) > nfailures:
                failed.append(delta)

        # The upload is complete. Start tracking changes afresh -- except for the operations that failed, which
        # stay queued so that the next upload tries them again. (A delta that did nothing by design, such as the
        # "delete" of a text row, recorded no failure and is dropped.)
        self.conInstanceDeltaTracker=ConInstanceDeltaTracker()
        self.conInstanceDeltaTracker.Deltas.extend(failed)

        if failures:
            wx.MessageBox("The following file operations failed:\n\n" + "\n".join(failures) +
                          "\n\nThey are still queued: Upload again to retry them.",
                          "Upload Errors", wx.OK|wx.ICON_ERROR)
        return len(failures) == 0


    #------------------
    # The page's name for the title bar: just the con name for a con instance; for a sub-page, the
    # breadcrumb from the owning con down to it (e.g. "ConFederation/Secrets"), dropping the series.
    def _PageBreadcrumb(self) -> str:
        if not self._isSubPage:
            return self.Conname
        parents=[c for c in self._FTPbasedir.split("/") if c][1:]   # drop the leading series component
        return "/".join(parents+[self.Conname])

    #------------------
    # Download a ConInstance
    def DownloadConInstancePage(self, pm=None) -> bool:
        # Clear out any old information
        self.Datasource=ConInstanceDatasource()
        self._pageExists=False      # Is there an index.html on the server for this page? (It may exist and still fail to load.)

        # Read the existing CIP
        # We have two versions, one in which DownloadConInstancePage() is called with a ProgressMessage already showing and one where it must create it
        if pm is None:
            with (ModalDialogManager(ProgressMessage2, f"Downloading '{self._FTPbasedir}/{self.Conname}/index.html'", parent=self) as pm):
                if not FTP().FileExists(f"{self._FTPbasedir}/{self.Conname}/index.html"):
                    LogError(f"DownloadConInstancePage(): '{self._FTPbasedir}/{self.Conname}/index.html' not found")
                    return False
                self._pageExists=True
                ret=self.DoConInstanceDownload(pm=pm)
        else:
            pm.Update(f"Downloading {self._FTPbasedir}/{self.Conname}/index.html")
            if not FTP().FileExists(f"{self._FTPbasedir}/{self.Conname}/index.html"):
                LogError(f"DownloadConInstancePage(): '{self._FTPbasedir}/{self.Conname}/index.html' not found")
                return False
            self._pageExists=True
            ret=self.DoConInstanceDownload(pm=pm)

        self.Title=f"Editing {self._PageBreadcrumb()}"
        self._grid.MakeTextLinesEditable()
        # Log("DownloadConInstancePage() exit.")
        return ret


    # ----------------------------------------------
    def DoConInstanceDownload(self, pm: ProgressMessage2) -> bool:

        ci=ConInstance(self._FTPbasedir, self._seriesname, self.Conname)

        if not ci.Download():
            return False

        pm.Update(f"{self._FTPbasedir}/{self.Conname}/index.html downloaded")

        self.topText.SetValue(ci.Toptext)
        self.tCredits.SetValue(ci.Credits)
        self.PrevConInstanceName=ci.PrevConInstanceName
        self.NextConInstanceName=ci.NextConInstanceName
        self._Datasource.Rows=ci.ConInstanceRows

        return True


    # ------------------
    def OnGridCellRightClick(self, event):
        self._grid.OnGridCellRightClick(event, self.m_GridPopup)

        row=event.GetRow()
        self._PopupInsertTextRow_RowNumber=row

        # The section headings insert a heading row above the clicked row, so they're offered only on a row
        if row < self.Datasource.NumRows:
            self.m_popupNewsletter.Enabled=True
            self.m_popupMiscellaneous.Enabled=True
            self.m_popupPublications.Enabled=True
            self.m_popupConventionReports.Enabled=True
            self.m_popupPhotosAndVideo.Enabled=True
            self.m_popupWSFSstuff.Enabled=True
            self.m_popupBidding.Enabled=True

        self.m_popupAddFiles.Enabled=True
        self.m_popupInsertText.Enabled=True
        self.m_popupInsertLink.Enabled=True
        self.m_popupCreateSubPage.Enabled=True

        # "Open Containing Page in Browser" is page-level (opens this CIP's index.html), so it's always available.
        self.m_popupOpenContainingPage.Enabled=True

        # "Move to Sub-Page" -- only when the clicked row is a movable file row and the page has at least one
        # created sub-page to move it into. (The handler validates a block selection and reports any issues.)
        if (row < self.Datasource.NumRows
                and not self.Datasource.Rows[row].IsTextRow
                and not self.Datasource.Rows[row].IsLinkRow
                and not self.Datasource.Rows[row].IsSubPageRow
                and any(rr.IsSubPageRow and rr.SiteFilename.strip() for rr in self.Datasource.Rows)):
            self.m_popupMoveToSubPage.Enabled=True

        # "Move to different con" -- move the selected rows (and their files) to a sibling con instance in this
        # series. Available when this series has other created cons and the click/selection is on a data row.
        if self.SiblingCons and (self._grid.HasSelection() or 0 <= row < self.Datasource.NumRows):
            self.m_popupMoveToDifferentCon.Enabled=True

        if row < self.Datasource.NumRows:
            self.m_popupDeleteRow.Enabled=True

        if self.Datasource.ColDefs[self._grid.clickedColumn].IsEditable == IsEditable.Maybe:
            self.m_popupAllowEditCell.Enabled=True

        if self._grid.clickedColumn == 0 and self._grid.clickedRow < self._grid.NumRows:
            if self._grid.clickedRow < self.Datasource.NumRows and \
                    not self.Datasource.Rows[self._grid.clickedRow].IsTextRow and \
                    not self.Datasource.Rows[self._grid.clickedRow].IsLinkRow:
                self.m_popupUpdateFile.Enabled=True

        # Enable "Regenerate PDF Header" when the row points to a PDF.
        if row < self.Datasource.NumRows:
            r=self.Datasource.Rows[row]
            if not r.IsTextRow and not r.IsLinkRow and ExtensionMatches(r.SiteFilename, ".pdf"):
                self.m_popupRegenPDFHeader.Enabled=True

        # Enable "Open row target in Browser" for any row with a live page/file: a file row, a link row, or a
        # created sub-page. Text rows and not-yet-created sub-pages (no SiteFilename) have no page.
        if row < self.Datasource.NumRows:
            r=self.Datasource.Rows[row]
            if not r.IsTextRow and r.SiteFilename.strip():
                self.m_popupOpenInBrowser.Enabled=True

        # "Replace URL" points a file or link row at a different URL. Not meaningful for a text heading or a
        # not-yet-created sub-page row.
        self.m_popupReplaceURL.Enabled=(row < self.Datasource.NumRows
                                        and not self.Datasource.Rows[row].IsTextRow
                                        and not self.Datasource.Rows[row].IsSubPageRow)
        self.m_popupLinkToPdfPage.Enabled=self.m_popupReplaceURL.Enabled   # the same rows: it's Replace URL by browsing

        # "View PDF" downloads a PDF file row and opens it in the default PDF app -- only for actual PDF files.
        self.m_popupViewPDF.Enabled=(row < self.Datasource.NumRows
                                     and not self.Datasource.Rows[row].IsTextRow
                                     and not self.Datasource.Rows[row].IsLinkRow
                                     and not self.Datasource.Rows[row].IsSubPageRow
                                     and ExtensionMatches(self.Datasource.Rows[row].SiteFilename, ".pdf"))

        self.PopupMenu(self.m_GridPopup, pos=self.gRowGrid.Position+event.Position)


    # ------------------
    # Regenerate the metadata and page header on a single already-uploaded PDF.
    # Downloads the row's PDF from the server, (re)applies current metadata and header, and uploads it
    # back. Returns "" on success or an error message.

    # This may be dumped after all pdfs in conpubs are brought up to current standards.
    def RegeneratePdfHeaderForRow(self, r, serverdir, pm) -> str:
        sitename=r.SiteFilename
        where=f"{serverdir.lstrip('/')}/{sitename}"      # dir-prefixed name, for the progress line
        CleanTitle=_CleanTitle(r.DisplayTitle)
        tmp_fd, tmp_path=tempfile.mkstemp(suffix=".pdf")
        os.close(tmp_fd)
        try:
            pm.Update(f"Downloading {where}")
            if not FTP().GetFile(serverdir, sitename, tmp_path):
                msg=f"Could not download '{serverdir}/{sitename}' from the server (file not present?)."
                LogError(msg)
                return msg
            pm.Update(f"Updating the header in {where}")
            try:
                AddStdMetadata(tmp_path, **self._BuildMetadata(CleanTitle, self._IsInNewsletterSection(r)))
                header_format, header_items=self._BuildPageHeader(CleanTitle)
                AddPdfPageHeader(tmp_path, header_format, header_items, logo=_g_headerLogo)
            except Exception as e:
                LogError(f"Failed to update metadata/header for '{sitename}':\n{e}")
                return f"Failed to update metadata/header for '{sitename}':\n{e}"
            pm.Update(f"Uploading {where}")
            if not FTP().CWD(serverdir) or not FTP().PutFile(tmp_path, sitename):
                msg=f"Could not upload '{sitename}' to the server."
                LogError(msg)
                return msg
            # Update the row to match the regenerated file so the grid and the con instance page
            # show the correct size (and page count).
            r.Size=os.path.getsize(tmp_path)/(1024**2)
            pages=GetPdfPageCount(tmp_path)
            if pages is not None:
                r.Pages=pages
            r.HeaderVersion=PDF_HEADER_VERSION      # just stamped at the current version
            return ""
        finally:
            try:
                os.remove(tmp_path)
            except Exception as e:
                Log(f"Could not delete temp file '{tmp_path}': {e}", isError=True)


    # Regenerate metadata+header for the clicked PDF, or for all selected rows when the
    # click landed on a selected row. Non-PDF rows in the selection are skipped.
    def OnPopupRegeneratePDFHeader(self, event):
        try:
            import fitz as _fitz_check  # noqa: F401
        except ImportError:
            wx.MessageBox("PyMuPDF is not installed — cannot regenerate the PDF header.", "PyMuPDF not installed", wx.OK|wx.ICON_WARNING)
            return

        # Operate on the whole selection only when the click landed inside it; otherwise just the clicked row.
        clicked=self._grid.clickedRow
        if self._grid.HasSelection():
            top, _, bottom, _=self._grid.LocateSelection()
        else:
            top=bottom=-1
        rownums=list(range(top, bottom+1)) if top <= clicked <= bottom else [clicked]

        # Keep only real PDF rows.
        rownums=[i for i in rownums if 0 <= i < self.Datasource.NumRows
                 and not self.Datasource.Rows[i].IsTextRow
                 and not self.Datasource.Rows[i].IsLinkRow
                 and ExtensionMatches(self.Datasource.Rows[i].SiteFilename, ".pdf")]
        if not rownums:
            return

        serverdir=f"{self._FTPbasedir}/{self.Conname}"   # full server dir -- includes the parent path for a sub-page
        failures=[]
        nsuccess=0
        with ModalDialogManager(ProgressMessage2, f"Regenerating {len(rownums)} PDF header(s)", parent=self) as pm:
            for i in rownums:
                err=self.RegeneratePdfHeaderForRow(self.Datasource.Rows[i], serverdir, pm)
                if err:
                    failures.append(err)
                else:
                    nsuccess+=1

            # The regenerated files have new sizes. Refresh the grid and re-upload index.html so both
            # the grid and the live con instance page reflect the updated sizes.
            if nsuccess > 0:
                self._grid.RefreshWxGridFromDatasource()
                pm.Update(f"Updating {self.Conname}/index.html")
                try:
                    ci=ConInstance(self._FTPbasedir, self._seriesname, self.Conname)
                    ci.Toptext=self.topText.GetValue()
                    ci.Credits=self.tCredits.GetValue()
                    ci.PrevConInstanceName=self.PrevConInstanceName
                    ci.NextConInstanceName=self.NextConInstanceName
                    ci.ConInstanceRows=self.Datasource.Rows
                    if not ci.Upload(self.Conname):
                        failures.append(f"Could not update '{self.Conname}/index.html' with the new sizes.")
                    else:
                        # The con instance index.html was re-uploaded with the new sizes, so it's now saved.
                        self.MarkAsSaved()
                        self.UpdateNeedsSavingFlag()    # Clear the " *" needs-saving marker in the title
                        self.Uploaded=True              # an explicit upload -- lets the series page tag this con on close
                except Exception as e:
                    LogError(f"OnPopupRegeneratePDFHeader: failed to re-upload index.html: {e}")
                    failures.append(f"Could not update '{self.Conname}/index.html': {e}")

            pm.Update(f"Regenerated {nsuccess} of {len(rownums)} PDF header(s)", delay=0.5)

        if failures:
            wx.MessageBox("\n".join(failures), "Regenerate PDF Header", wx.OK|wx.ICON_ERROR)


    # ------------------
    # Open the web page corresponding to the clicked row in the user's default browser:
    #   file row     -> the file's URL on fanac.org (the browser renders the PDF/image)
    #   link row     -> the foreign URL it points to
    #   sub-page row -> that sub-page's index.html
    # The menu item is only enabled for rows that have a live page (see OnGridCellRightClick).
    def OnPopupOpenInBrowser(self, event):
        row=self._grid.clickedRow
        if row < 0 or row >= self.Datasource.NumRows:
            return
        r=self.Datasource.Rows[row]
        if r.IsTextRow:
            return

        if r.IsLinkRow:
            # FindLinkInString strips the scheme on download, so a foreign link is stored scheme-relative.
            url=r.SiteFilename.strip()
            if url.startswith("//"):
                url="https:"+url
            elif "://" not in url:
                url="https://"+url
        else:
            if not r.SiteFilename.strip():
                return
            base=self._PagePublicURL()
            if r.IsSubPageRow:
                url=base+quote(r.SiteFilename.strip(), safe='')+"/index.html"
            else:
                url=base+quote(r.SiteFilename.strip(), safe='')

        webbrowser.open(url)


    # ------------------
    # Download a PDF file row's file and open it in the system default PDF application. A not-yet-uploaded row
    # is shown as the upload will send it: a temp copy of its local PDF with the metadata and page header
    # applied (the local file itself is untouched). Any other PDF row is downloaded from the server to a temp
    # file first.
    def OnPopupViewPDF(self, event):
        row=self._grid.clickedRow
        if row < 0 or row >= self.Datasource.NumRows:
            return
        r=self.Datasource.Rows[row]
        if r.IsTextRow or r.IsLinkRow or r.IsSubPageRow or not ExtensionMatches(r.SiteFilename, ".pdf"):
            return

        fname=r.SiteFilename.strip()
        # Name the temp file after the real file (minus any characters illegal in a Windows filename) so the
        # PDF viewer shows a sensible title.
        localpath=os.path.join(tempfile.mkdtemp(), re.sub(r'[<>:"/\\|?*]', "_", fname))
        pending=any(d.Verb in ("add", "replace") and d.Con is r for d in self.conInstanceDeltaTracker.Deltas)
        if pending and r.SourcePathname and os.path.exists(r.SourcePathname):
            try:
                import fitz as _fitz_check  # noqa: F401
                add_header=True
            except ImportError:
                add_header=False        # (the upload warns about this; a preview just goes without the header)
            # Exactly what UploadConInstanceFiles() does for an add or replace
            CleanTitle=_CleanTitle(r.DisplayTitle)
            metadata=self._BuildMetadata(CleanTitle, self._IsInNewsletterSection(r))
            header_format, header_items=self._BuildPageHeader(CleanTitle)
            with ModalDialogManager(ProgressMessage2, f"Preparing {fname} as it will be uploaded", parent=self) as pm:
                try:
                    shutil.copy2(r.SourcePathname, localpath)
                    self._StampPdf(localpath, fname, metadata, add_header, header_format, header_items)
                except Exception as e:
                    LogError(f"View PDF: could not prepare '{r.SourcePathname}': {e}")
                    wx.MessageBox(f"Could not prepare '{fname}' for viewing:\n{e}", "View PDF", wx.OK|wx.ICON_ERROR)
                    return
        else:
            serverdir=f"{self._FTPbasedir}/{self.Conname}"   # the row's full server dir (handles sub-pages too)
            with ModalDialogManager(ProgressMessage2, f"Downloading {fname}", parent=self) as pm:
                if not FTP().GetFile(serverdir, fname, localpath):
                    LogError(f"View PDF: could not download '{serverdir}/{fname}'")
                    wx.MessageBox(f"Could not download '{fname}' from the server.", "View PDF", wx.OK|wx.ICON_ERROR)
                    return

        try:
            os.startfile(localpath)     # Windows: open in the default PDF application
        except Exception as e:
            LogError(f"View PDF: could not open '{localpath}': {e}")
            wx.MessageBox(f"Could not open '{fname}' in the default PDF viewer.", "View PDF", wx.OK|wx.ICON_ERROR)


    # ------------------
    # The page's own public URL on fanac.org, ending in "/". _FTPbasedir/Conname is the page's full
    # server dir (handles sub-pages); the trailing "/" serves its index.html.
    def _PagePublicURL(self) -> str:
        segs=[s for s in self._FTPbasedir.split("/") if s]+[self.Conname]
        return "https://www.fanac.org/conpubs/"+"/".join(quote(s, safe='') for s in segs)+"/"


    # ------------------
    # Open this whole con instance page (its index.html) in the browser, regardless of the clicked row,
    # so the user can see all the rows as they appear on the live website.
    def OnPopupOpenContainingPage(self, event):
        webbrowser.open(self._PagePublicURL()+"index.html")


    # ------------------
    def OnGridCellDoubleClick(self, event):
        self._grid.OnGridCellDoubleClick(event)

        # Doubleclicking on and empty cell 0 of a line brings up a popup menu of standard text headings and makes th elink into a text row.
        row=event.GetRow()
        self._PopupInsertTextRow_RowNumber=row

        # Double-clicking a sub-page row opens it -- creating it (seeded from its Notes) on first entry,
        # exactly like double-clicking an unlinked con row on a ConSeries page.
        if row < self.Datasource.NumRows and self.Datasource.Rows[row].IsSubPageRow:
            self._EnterSubPage(row)
            return

        if row > self.Datasource.NumRows:
            return  # We do nothing when you double-click in an empty cell beyond the 1st empty row
        if event.GetCol() > 0:
            return  # Only doubleclicks on the first column work
        if self._grid.Grid.GetCellValue(row, 0) != "":
            return  # Only of the 1st cell is empty

        # OK, we're going to turn this row -- which may need to be added -- into text row
        if row >= self.Datasource.NumRows:
            self._grid.ExpandDataSourceToInclude(row, 0)  # If we're inserting past the end of the datasource, insert empty rows as necessary to fill in between
            self._grid.InsertEmptyRows(row, 1)
        self.Datasource.Rows[row].IsTextRow=True

        self.m_popupNewsletter.Enabled=True
        self.m_popupMiscellaneous.Enabled=True
        self.m_popupPublications.Enabled=True
        self.m_popupConventionReports.Enabled=True
        self.m_popupPhotosAndVideo.Enabled=True
        self.m_popupWSFSstuff.Enabled=True
        self.m_popupBidding.Enabled=True

        self.m_popupCopy.Enabled=False
        self.m_popupAddFiles.Enabled=False
        self.m_popupInsertText.Enabled=False
        self.m_popupInsertLink.Enabled=False
        self.m_popupUpdateFile.Enabled=False
        self.m_popupReplaceURL.Enabled=False
        self.m_popupLinkToPdfPage.Enabled=False
        self.m_popupViewPDF.Enabled=False
        self.m_popupMoveToDifferentCon.Enabled=False
        self.m_popupAllowEditCell.Enabled=False
        self.m_popupDeleteRow.Enabled=False

        # This caches row number for popup's use
        self.PopupMenu(self.m_GridPopup, pos=self.gRowGrid.Position+event.Position)

    # ------------------
    # Open a sub-page (SP) row for editing. On first entry an SP that does not yet exist is created on the
    # server -- its index.html seeded (once) from the row's Notes -- then the row is marked linked, mirroring
    # how an unlinked con row on a ConSeries page is created when you enter it.
    def _EnterSubPage(self, row: int) -> None:
        r=self.Datasource.Rows[row]
        spname=r.DisplayTitle.strip()
        if spname == "":
            return
        parentpath=f"{self._FTPbasedir}/{self.Conname}"   # sub-pages live under the current page's directory
        folder=r.SiteFilename.strip()
        if folder == "":
            folder=RemoveAccents(spname)
            # The row looks un-created, but a folder of this name may already exist on the server (a name
            # collision, a reused name, or a lost SiteFilename). If it does, adopt it -- never overwrite a
            # real page with a blank one -- and skip the "create?" prompt.
            if FTP().FileExists(f"{parentpath}/{folder}/index.html"):
                r.SiteFilename=folder
                self.RefreshWindow()
                self.UpdateNeedsSavingFlag()
            else:
                # Not yet created. Confirm, then create the sub-page (seeded from this row's Notes) on entry.
                if wx.ID_YES != wxMessageBox(f"No sub-page exists for '{spname}'. Do you wish to create one?", style=wx.YES_NO):
                    return
                with ModalDialogManager(ProgressMessage2, f"Creating sub-page '{spname}'", parent=self) as pm:
                    ci=ConInstance(parentpath, self._seriesname, folder)
                    ci.IsSubPage=True
                    ci.RootSeriesName=self._rootSeriesName
                    ci.RootConName=self._rootConName
                    ci.Toptext=r.Notes      # one-time seed from the row's Notes; independent thereafter
                    ci.Credits=""
                    ci.ConInstanceRows=[]
                    if not ci.Upload(folder):
                        wx.MessageBox(f"Could not create the sub-page '{spname}'.", "Create Sub-Page failed", wx.OK|wx.ICON_ERROR)
                        return
                r.SiteFilename=folder       # the SP now exists -> mark the row as a working (linked) folder link
                self.RefreshWindow()
                self.UpdateNeedsSavingFlag()

        # Open the sub-page for editing (it now exists on the server).
        with ModalDialogManager(ConInstanceDialogClass, parentpath, self._seriesname, folder, "", "",
                                Create=False, is_subpage=True,
                                rootSeriesName=self._rootSeriesName, rootConName=self._rootConName) as dlg:
            if len(dlg.ReturnMessage) > 0:
                wx.MessageBox(dlg.ReturnMessage)
                return
            dlg.ShowModal()
            # Roll-up happens ONLY when the user explicitly uploaded the sub-page -- never from browsing it. If it
            # was uploaded and every PDF in it (and in anything nested under it) is now current, record that on
            # this page's roll-up marker for the sub-page row. Raise-only; the change marks this page as needing
            # saving, so the ordinary (prompted) save-on-close persists it to the server -- we never auto-upload.
            spUploaded=dlg.Uploaded
            spCip, spPdf=dlg.RollupDoneVersions()
        if spUploaded and spCip and spPdf and (r.DoneCipVersion < spCip or r.DonePdfVersion < spPdf):
            r.DoneCipVersion=spCip
            r.DonePdfVersion=spPdf
            self.RefreshWindow()

    # ------------------
    # RMB "Create Sub-Page": add a (not-yet-created) sub-page row. Like filling in a con row on a ConSeries
    # page, this only records the row; the SP itself is created when the user double-clicks to enter it.
    def OnPopupCreateSubPage(self, event):
        name=MessageBoxInput("Enter the name of the new sub-page.", title="Create Sub-Page", Parent=self)
        if name is None or name.strip() == "":
            return
        name=name.strip()
        irow=self._grid.clickedRow
        if irow > self.Datasource.NumRows:
            irow=self.Datasource.NumRows
        self._grid.InsertEmptyRows(irow, 1)
        r=self.Datasource.Rows[irow]
        r.IsSubPageRow=True
        r.DisplayTitle=name
        r.SiteFilename=""       # uncreated until the user enters it
        self.RefreshWindow()

    # ------------------
    # Per-cell grid hook (runs after each refresh): give the Display Name cell of a sub-page row a folder
    # icon so it is recognizable as a link to a lower page. The full grid rebuild resets renderers, so this
    # re-applies it each time; non-sub-page cells keep the default renderer.
    def _DecorateSubPageCell(self, icol: int, irow: int) -> None:
        if irow < self.Datasource.NumRows and icol == 0 and self.Datasource.Rows[irow].IsSubPageRow:
            self._grid.Grid.SetCellRenderer(irow, icol, _SubPageCellRenderer())

    # ------------------
    # RMB "Move to Sub-Page...": move the selected file row(s) into one of this page's existing sub-pages.
    # Each file is moved on the server (fetch -> regenerate its PDF header for the sub-page -> upload into the
    # sub-page dir -> remove the original), both index.html pages are rewritten, and the rows move from this
    # page to the sub-page. Only ordinary file rows are eligible.
    def OnPopupMoveToSubPage(self, event):
        # Act on the selection only when the right-click lands inside it; otherwise on just the clicked row.
        clicked=self._grid.clickedRow
        if self._grid.HasSelection():
            top, _, bottom, _=self._grid.LocateSelection()
            if not (top <= clicked <= bottom):
                top=bottom=clicked
        else:
            top=bottom=clicked
        if top < 0 or top >= self.Datasource.NumRows:
            return
        if bottom >= self.Datasource.NumRows:
            bottom=self.Datasource.NumRows-1
        rows=self.Datasource.Rows[top:bottom+1]

        # Only ordinary file rows can be moved. Text headings, external links, and sub-page rows cannot.
        movable=[r for r in rows if not r.IsTextRow and not r.IsLinkRow and not r.IsSubPageRow]
        if len(movable) != len(rows):
            wx.MessageBox("Only files can be moved into a sub-page.\n\nText headings, external links, and sub-page rows "
                          "cannot be moved -- select only file rows and try again.",
                          "Cannot move these rows", wx.OK|wx.ICON_WARNING)
            return
        if not movable:
            return

        # The target must be an existing (created) sub-page of this page.
        subpages=[r for r in self.Datasource.Rows if r.IsSubPageRow and r.SiteFilename.strip()]
        if not subpages:
            wx.MessageBox("This page has no created sub-pages to move files into.\n\nCreate a sub-page (RMB -> Create "
                          "Sub-Page) and enter it (double-click) so it exists on the server, then try again.",
                          "No sub-page available", wx.OK|wx.ICON_WARNING)
            return

        with wx.SingleChoiceDialog(self, f"Move {len(movable)} file(s) into which sub-page?", "Move to Sub-Page",
                                   [r.DisplayTitle.strip() for r in subpages]) as dlg:
            if dlg.ShowModal() != wx.ID_OK:
                return
            target=subpages[dlg.GetSelection()]

        sp_folder=target.SiteFilename.strip()
        sp_display=target.DisplayTitle.strip()
        if wx.ID_YES != wxMessageBox(f"Move {len(movable)} file(s) into sub-page '{sp_display}'?\n\nThe file(s) will be moved on "
                                     f"the server now and their PDF headers regenerated for the sub-page; both pages are updated.",
                                     style=wx.YES_NO):
            return

        p_dir=f"{self._FTPbasedir}/{self.Conname}"
        sp_dir=f"{p_dir}/{sp_folder}"
        moved=[]
        failures=[]
        with ModalDialogManager(ProgressMessage2, f"Moving {len(movable)} file(s) to '{sp_display}'", parent=self) as pm:
            for r in movable:
                if r.SiteFilename.strip() == "":
                    continue
                pm.Update(f"Moving {r.DisplayTitle}")
                try:
                    if self._MoveFileToSubPage(r, p_dir, sp_dir, sp_folder, sp_display):
                        moved.append(r)
                    else:
                        failures.append(r.DisplayTitle)
                except Exception as e:
                    LogError(f"Move to sub-page failed for '{r.DisplayTitle}': {e}")
                    failures.append(r.DisplayTitle)

            if moved:
                pm.Update(f"Updating sub-page '{sp_display}'")
                spci=self._AppendRowsToSubPage(sp_folder, moved)
                if spci is None:
                    failures.append(f"(could not update sub-page '{sp_display}' page)")
                else:
                    # The sub-page just gained files (stamped current for it). If it is now fully current, raise
                    # this page's roll-up marker for its sub-page row, so re-uploading this page below records it
                    # (and this page can in turn be certified up to its own parent). Raise-only.
                    cip, pdf=_CertifyRows(spci.ConInstanceRows)
                    if cip and pdf and (target.DoneCipVersion < cip or target.DonePdfVersion < pdf):
                        target.DoneCipVersion=cip
                        target.DonePdfVersion=pdf
                # Drop the moved rows from this page's datasource, then re-upload its index.html (plus any
                # remaining pending file changes). The moved files' server copies are already gone / their
                # pending adds cancelled.
                for r in moved:
                    if r in self.Datasource.Rows:
                        self.Datasource.Rows.remove(r)
                pm.Update(f"Updating {self.Conname}")
                if not self.UploadConInstancePage(pm=pm):
                    failures.append(f"(could not update '{self.Conname}' page)")
                else:
                    self.Uploaded=True      # an explicit upload of this page (part of the move)
            pm.Update(f"Moved {len(moved)} of {len(movable)} file(s)", delay=0.5)

        # Refresh the grid AFTER the progress dialog has closed so the removed rows actually disappear from
        # the view -- a grid rebuild issued while the modal progress dialog is up does not repaint reliably.
        if moved:
            self._grid.RefreshWxGridFromDatasource()
            self._grid.Grid.ForceRefresh()
            self.UpdateNeedsSavingFlag()
        if failures:
            wx.MessageBox("Some items could not be fully moved:\n\n"+"\n".join(failures), "Move to Sub-Page", wx.OK|wx.ICON_ERROR)

    # ------------------
    # Does this row have queued (not yet uploaded) file changes?
    def _HasPendingChanges(self, r) -> bool:
        return any(d.Con is r for d in self.conInstanceDeltaTracker.Deltas)

    # Where a row's current bytes are when it is moved elsewhere: None if they are only in the local file (a pending
    # add or replace -- the server copy, if any, is stale), else the file's name on the server (its ORIGINAL name
    # while a rename is still pending, since the rename has not happened on the server yet).
    def _ServerSourceName(self, r) -> str|None:
        deltas=[d for d in self.conInstanceDeltaTracker.Deltas if d.Con is r]
        if any(d.Verb in ("add", "replace") for d in deltas):
            return None
        return next((d.Oldname.strip() for d in deltas if d.Verb == "rename" and d.Oldname.strip()), r.SiteFilename.strip())

    # ------------------
    # Move one file row's bytes to the sub-page's server directory and remove the original. Handles both an
    # already-uploaded file (download from this page's dir, then delete it) and a not-yet-uploaded local add
    # (copy the local file, then cancel its pending "add"). Regenerates the PDF header/metadata for the
    # sub-page. Does NOT touch either index.html -- the caller rewrites both once. Returns True on success.
    def _MoveFileToSubPage(self, r, p_dir: str, sp_dir: str, sp_folder: str, sp_display: str) -> bool:
        fname=r.SiteFilename.strip()
        servername=self._ServerSourceName(r)
        tmp_fd, tmp_path=tempfile.mkstemp(suffix=os.path.splitext(fname)[1] or ".pdf")
        os.close(tmp_fd)
        try:
            # 1) Get the file's bytes into tmp_path.
            if servername is None:
                if not os.path.exists(r.SourcePathname):
                    LogError(f"Move to sub-page: local file '{r.SourcePathname}' not found")
                    return False
                shutil.copy2(r.SourcePathname, tmp_path)
            else:
                if not FTP().GetFile(p_dir, servername, tmp_path):
                    LogError(f"Move to sub-page: could not download '{p_dir}/{servername}'")
                    return False

            # 2) Regenerate metadata + header for the sub-page (PDFs only).
            if ExtensionMatches(fname, ".pdf"):
                CleanTitle=_CleanTitle(r.DisplayTitle)
                AddStdMetadata(tmp_path, **self._BuildSubPageMetadata(sp_display, CleanTitle))
                header_format, header_items=self._BuildSubPageHeader(sp_folder, sp_display, CleanTitle)
                try:
                    AddPdfPageHeader(tmp_path, header_format, header_items, logo=_g_headerLogo)
                    r.HeaderVersion=PDF_HEADER_VERSION       # just stamped at the current version, for the sub-page
                except Exception as e:
                    LogError(f"Move to sub-page: header regen failed for '{fname}': {e}")

            # 3) Upload into the sub-page directory.
            if not (FTP().CWD(sp_dir) and FTP().PutFile(tmp_path, fname)):
                LogError(f"Move to sub-page: could not upload '{fname}' to '{sp_dir}'")
                return False

            # 4) Remove the original. With pending changes, Delete() drops them and queues the deletion of whatever
            # is on the server (nothing for a pending add; the original name for a pending rename), which the
            # re-upload of this page that follows carries out. Otherwise delete the server file now.
            if self._HasPendingChanges(r):
                self.conInstanceDeltaTracker.Delete(r)
            elif FTP().CWD(p_dir):
                FTP().DeleteFile(fname)

            # Refresh the row's size/page count from the regenerated file (best effort).
            try:
                r.Size=os.path.getsize(tmp_path)/(1024**2)
                pages=GetPdfPageCount(tmp_path)
                if pages is not None:
                    r.Pages=pages
            except Exception:
                pass
            return True
        finally:
            try:
                os.remove(tmp_path)
            except Exception:
                pass

    # ------------------
    # Header format/items for a file that now lives on sub-page `sp_folder`: the header links to the sub-page's
    # URL and shows the sub-page's name. Parallels _BuildPageHeader, but for the sub-page and without dates.
    def _BuildSubPageHeader(self, sp_folder: str, sp_display: str, item_title: str) -> tuple[str, list]:
        segs=[s for s in self._FTPbasedir.split("/") if s]+[self.Conname, sp_folder]
        sp_url="https://www.fanac.org/conpubs/"+"/".join(quote(s, safe='') for s in segs)+"/"
        fmt="{}: {}  --  from {}"
        items=[sp_url, sp_display, item_title, "https://www.fanac.org/conpubs/", "fanac.org/conpubs"]
        return fmt, items

    # ------------------
    def _BuildSubPageMetadata(self, sp_display: str, CleanTitle: str) -> dict:
        conname=self._ConNameForPdf()
        keywords=[self._seriesname, conname, sp_display, CleanTitle,
                  "fanac.org", "fan history", "science fiction convention"]
        return dict(title=f'{sp_display}: {CleanTitle}',
                    author=self.Credits,
                    subject=f'Science fiction convention; {self._seriesname}; {conname}; {sp_display}; fan history; fanac.org',
                    keywords=", ".join(filter(None, keywords)))

    # ------------------
    # Add the moved file rows to the sub-page's index.html: download the sub-page, append, re-upload. The
    # sub-page's own dialog is not open, so this works directly on a ConInstance (like prev/next regeneration).
    # Returns the uploaded ConInstance (so the caller can re-certify the sub-page from its final rows), or None.
    def _AppendRowsToSubPage(self, sp_folder: str, moved: list) -> ConInstance|None:
        sp_basedir=f"{self._FTPbasedir}/{self.Conname}"
        ci=ConInstance(sp_basedir, self._seriesname, sp_folder)
        if not ci.Download():
            LogError(f"Move to sub-page: could not download sub-page '{sp_folder}' to update it")
            return None
        ci.IsSubPage=True
        ci.RootSeriesName=self._rootSeriesName
        ci.RootConName=self._rootConName
        for r in moved:
            nr=ConInstanceRow()
            nr.DisplayTitle=r.DisplayTitle
            nr.SiteFilename=r.SiteFilename
            nr.Notes=r.Notes
            nr.Size=r.Size
            nr.Pages=r.Pages
            nr.HeaderVersion=r.HeaderVersion    # the moved PDF was just stamped current for the sub-page
            ci.ConInstanceRows.append(nr)
        if not ci.Upload(sp_folder):
            return None
        return ci

    # ------------------
    # "Move to different con": move the selected rows (and their files) to another created con instance in this
    # series. File rows are copied with their PDF header/metadata re-stamped for the target con and auto-renamed
    # on a name collision; text and link rows carry over as-is; a sub-page row relocates its whole folder (after
    # a warning). The moved rows are appended to the target's index.html in their original order; only once the
    # target has been updated are the originals removed from this con and its index.html re-uploaded. On success
    # the source dialog closes and the target con opens for editing.
    def OnPopupMoveToDifferentCon(self, event):
        if not self.SiblingCons:
            wx.MessageBox("There are no other created conventions in this series to move rows into.",
                          "Move to different con", wx.OK|wx.ICON_WARNING)
            return

        # Act on the selection only when the right-click lands inside it; otherwise on just the clicked row.
        clicked=self._grid.clickedRow
        if self._grid.HasSelection():
            top, _, bottom, _=self._grid.LocateSelection()
            if not (top <= clicked <= bottom):
                top=bottom=clicked
        else:
            top=bottom=clicked
        if top < 0 or top >= self.Datasource.NumRows:
            return
        bottom=min(bottom, self.Datasource.NumRows-1)
        movers=self.Datasource.Rows[top:bottom+1]
        if not movers:
            return

        if any(r.IsSubPageRow and r.SiteFilename.strip() for r in movers):
            if wx.ID_YES != wxMessageBox("The selection includes a sub-page, whose whole folder will be moved to the other "
                                         "convention and its files re-stamped for it.\n\nProceed?", style=wx.YES_NO|wx.NO_DEFAULT):
                return

        names=[n for (n, _, _) in self.SiblingCons]
        movedList="\n".join("    "+(r.DisplayTitle.strip() or r.SiteFilename.strip() or "(text line)") for r in movers)
        with wx.SingleChoiceDialog(self, f"Move these {len(movers)} row(s):\n\n{movedList}\n\nto which convention?",
                                   f"Move {len(movers)} rows", names) as dlg:
            if dlg.ShowModal() != wx.ID_OK:
                return
            tgt_name, tgt_dates, tgt_folder=self.SiblingCons[dlg.GetSelection()]

        # Final confirmation: spell out exactly what is about to happen before anything touches the server.
        if wx.ID_OK != wxMessageBox(f"Move these {len(movers)} row(s) from '{self.Conname}' to '{tgt_name}':\n\n{movedList}\n\n"
                                    f"Their files will be copied to '{tgt_name}' (PDFs re-stamped for it, any name clash "
                                    f"auto-renamed), the originals then removed from '{self.Conname}', and '{tgt_name}' "
                                    f"opened for editing.", style=wx.OK|wx.CANCEL):
            return

        src_dir=f"{self._FTPbasedir}/{self.Conname}"
        tgt_dir=f"{self._FTPbasedir}/{tgt_folder}"

        moved=[]            # (originalRow, newTargetRow) pairs successfully copied to the target
        failures=[]
        targetUpdated=False
        with ModalDialogManager(ProgressMessage2, f"Moving {len(movers)} row(s) to '{tgt_name}'", parent=self) as pm:
            existing={n.lower() for n in FTP().Nlst(tgt_dir)}   # names already in the target dir (for auto-rename)

            # 1) Copy each row's content to the target (nothing is deleted from the source yet).
            for r in movers:
                pm.Update(f"Copying {r.DisplayTitle.strip() or r.SiteFilename.strip() or 'text line'}")
                try:
                    if r.IsTextRow or r.IsLinkRow:
                        moved.append((r, r.Copy()))                 # a row with no file of ours -- just carry it over
                    elif r.IsSubPageRow:
                        nr=self._CopySubPageToCon(r, src_dir, tgt_dir, tgt_folder, existing)
                        if nr is None: failures.append(r.DisplayTitle.strip() or r.SiteFilename.strip())
                        else: moved.append((r, nr))
                    else:
                        nr=self._CopyFileRowToCon(r, src_dir, tgt_dir, tgt_name, tgt_folder, tgt_dates, existing)
                        if nr is None: failures.append(r.DisplayTitle.strip() or r.SiteFilename.strip())
                        else: moved.append((r, nr))
                except Exception as e:
                    LogError(f"Move to different con failed for '{r.DisplayTitle}': {e}")
                    failures.append(r.DisplayTitle.strip() or r.SiteFilename.strip())

            # 2) Append the copied rows to the target's index.html, in order (only if every copy succeeded).
            if moved and not failures:
                pm.Update(f"Updating '{tgt_name}'")
                if self._AppendRowsToCon(tgt_folder, [nr for _, nr in moved]):
                    targetUpdated=True
                else:
                    failures.append(f"(could not update the '{tgt_name}' page)")

            # 3) Only once the target is safely updated: delete the originals and re-upload this page.
            if targetUpdated:
                for r, _ in moved:
                    if r.IsTextRow or r.IsLinkRow:
                        pass                                        # nothing on the server
                    elif r.IsSubPageRow and r.SiteFilename.strip():
                        FTP().DeleteDir(f"{src_dir}/{r.SiteFilename.strip()}")
                    elif r.SiteFilename.strip():                    # file row
                        if self._HasPendingChanges(r):
                            # Drop the pending changes and queue deletion of the original server file, if any (none
                            # for a pending add; the original name for a pending rename). The re-upload below does it.
                            self.conInstanceDeltaTracker.Delete(r)
                        elif FTP().CWD(src_dir):
                            FTP().DeleteFile(r.SiteFilename.strip())
                    if r in self.Datasource.Rows:
                        self.Datasource.Rows.remove(r)
                pm.Update(f"Updating {self.Conname}")
                if not self.UploadConInstancePage(pm=pm):
                    failures.append(f"(could not update the source '{self.Conname}' page)")
                else:
                    self.MarkAsSaved()
            pm.Update(f"Moved {len(moved)} of {len(movers)} row(s)", delay=0.5)

        if targetUpdated:
            self._grid.RefreshWxGridFromDatasource()
            self._grid.Grid.ForceRefresh()
            self.UpdateNeedsSavingFlag()
        if failures:
            wx.MessageBox("Some rows could not be fully moved:\n\n"+"\n".join(failures), "Move to different con", wx.OK|wx.ICON_ERROR)
            return
        if not targetUpdated:
            return

        # Success: close this (source) dialog and ask the con-series window to open the target for editing.
        self._moveToConNext=tgt_name
        self.EndModal(wx.ID_OK)

    # ------------------
    # A name not already used in the target directory: fname as-is, or "name (1).ext", "name (2).ext", ...
    # Reserves the returned name in `existing` so a batch of moves can't collide with each other.
    def _UniqueNameInDir(self, fname: str, existing: set) -> str:
        if fname.lower() not in existing:
            existing.add(fname.lower())
            return fname
        base, ext=os.path.splitext(fname)
        i=1
        while f"{base} ({i}){ext}".lower() in existing:
            i+=1
        newname=f"{base} ({i}){ext}"
        existing.add(newname.lower())
        return newname

    # ------------------
    # PDF page-header format/items for a file that now lives on con instance `conname` (in folder `confolder`,
    # dates `conDates`). Mirrors _BuildPageHeader but for an arbitrary target con rather than this dialog's own.
    def _BuildPageHeaderFor(self, conname: str, confolder: str, conDates: str, item_title: str) -> tuple[str, list]:
        segs=[s for s in self._FTPbasedir.split("/") if s]+[confolder]
        instance_url="https://www.fanac.org/conpubs/"+"/".join(quote(s, safe='') for s in segs)+"/"
        items=[instance_url, conname, item_title]
        if conDates.strip():
            fmt="{}: {} ({})  --  from {}"
            items.append(conDates.strip())
        else:
            fmt="{}: {}  --  from {}"
        items+=["https://www.fanac.org/conpubs/", "fanac.org/conpubs"]
        return fmt, items

    # ------------------
    def _BuildMetadataFor(self, conname: str, CleanTitle: str) -> dict:
        keywords=[self._seriesname, conname, CleanTitle, "fanac.org", "fan history", "science fiction convention"]
        return dict(title=f'{conname}: {CleanTitle}',
                    author=self.Credits,
                    subject=f'Science fiction convention; {self._seriesname}; {conname}; fan history; fanac.org',
                    keywords=", ".join(filter(None, keywords)))

    # ------------------
    # Copy one file row's file into the target con's directory (re-stamping a PDF's header/metadata for the
    # target con, and auto-renaming on a name collision). Does NOT delete the source. Returns the row to add to
    # the target page, or None on failure.
    def _CopyFileRowToCon(self, r, src_dir: str, tgt_dir: str, tgt_name: str, tgt_folder: str, tgt_dates: str, existing: set):
        fname=r.SiteFilename.strip()
        if not fname:
            return None
        newname=self._UniqueNameInDir(fname, existing)
        servername=self._ServerSourceName(r)
        tmp_fd, tmp_path=tempfile.mkstemp(suffix=os.path.splitext(fname)[1] or ".pdf")
        os.close(tmp_fd)
        try:
            if servername is None:
                if not os.path.exists(r.SourcePathname):
                    LogError(f"Move to con: local file '{r.SourcePathname}' not found")
                    return None
                shutil.copy2(r.SourcePathname, tmp_path)
            else:
                if not FTP().GetFile(src_dir, servername, tmp_path):
                    LogError(f"Move to con: could not download '{src_dir}/{servername}'")
                    return None

            if ExtensionMatches(fname, ".pdf"):
                CleanTitle=_CleanTitle(r.DisplayTitle)
                AddStdMetadata(tmp_path, **self._BuildMetadataFor(tgt_name, CleanTitle))
                fmt, items=self._BuildPageHeaderFor(tgt_name, tgt_folder, tgt_dates, CleanTitle)
                try:
                    AddPdfPageHeader(tmp_path, fmt, items, logo=_g_headerLogo)
                except Exception as e:
                    LogError(f"Move to con: header regen failed for '{fname}': {e}")

            if not (FTP().CWD(tgt_dir) and FTP().PutFile(tmp_path, newname)):
                LogError(f"Move to con: could not upload '{newname}' to '{tgt_dir}'")
                return None

            nr=r.Copy()
            nr.SiteFilename=newname
            if ExtensionMatches(fname, ".pdf"):
                nr.HeaderVersion=PDF_HEADER_VERSION     # just re-stamped at the current version for the target con
            try:
                nr.Size=os.path.getsize(tmp_path)/(1024**2)
                pages=GetPdfPageCount(tmp_path)
                if pages is not None:
                    nr.Pages=pages
            except Exception:
                pass
            return nr
        finally:
            try:
                os.remove(tmp_path)
            except Exception:
                pass

    # ------------------
    # Sub-page header/metadata builders used when re-stamping a sub-page's files (parallel to
    # _BuildSubPageHeader/_BuildSubPageMetadata, which build for this dialog's own page). The header URL is
    # built from the sub-page's FULL server directory, so it is correct at any nesting depth. owning_con is the
    # top con instance the sub-page belongs to (used only in the metadata).
    def _BuildSubPageHeaderForDir(self, sp_dir: str, sp_display: str, item_title: str) -> tuple[str, list]:
        segs=[s for s in sp_dir.split("/") if s]
        sp_url="https://www.fanac.org/conpubs/"+"/".join(quote(s, safe='') for s in segs)+"/"
        fmt="{}: {}  --  from {}"
        items=[sp_url, sp_display, item_title, "https://www.fanac.org/conpubs/", "fanac.org/conpubs"]
        return fmt, items

    def _BuildSubPageMetadataFor(self, owning_con: str, sp_display: str, CleanTitle: str) -> dict:
        keywords=[self._seriesname, owning_con, sp_display, CleanTitle, "fanac.org", "fan history", "science fiction convention"]
        return dict(title=f'{sp_display}: {CleanTitle}',
                    author=self.Credits,
                    subject=f'Science fiction convention; {self._seriesname}; {owning_con}; {sp_display}; fan history; fanac.org',
                    keywords=", ".join(filter(None, keywords)))

    # ------------------
    # Re-stamp one sub-page PDF (in the sub-page's full dir sp_dir) with the header/metadata for that sub-page,
    # and refresh the row's size/pages. Returns True if it was re-stamped and uploaded; a failure is logged.
    def _RestampSubPagePdf(self, row, sp_dir: str, owning_con: str, sp_display: str, pm=None) -> bool:
        fname=row.SiteFilename.strip()
        if not fname:
            return False
        where=f"{sp_dir.lstrip('/')}/{fname}"        # dir-prefixed name, for the progress line
        tmp_fd, tmp_path=tempfile.mkstemp(suffix=".pdf")
        os.close(tmp_fd)
        try:
            if pm is not None:
                pm.Update(f"Downloading {where}")
            if not FTP().GetFile(sp_dir, fname, tmp_path):
                LogError(f"Could not download sub-page file '{sp_dir}/{fname}' to re-stamp it")
                return False
            if pm is not None:
                pm.Update(f"Updating the header in {where}")
            CleanTitle=_CleanTitle(row.DisplayTitle)
            AddStdMetadata(tmp_path, **self._BuildSubPageMetadataFor(owning_con, sp_display, CleanTitle))
            fmt, items=self._BuildSubPageHeaderForDir(sp_dir, sp_display, CleanTitle)
            AddPdfPageHeader(tmp_path, fmt, items, logo=_g_headerLogo)
            if pm is not None:
                pm.Update(f"Uploading {where}")
            if not (FTP().CWD(sp_dir) and FTP().PutFile(tmp_path, fname)):
                LogError(f"Could not upload the re-stamped '{fname}' to '{sp_dir}'")
                return False
            row.HeaderVersion=PDF_HEADER_VERSION    # just stamped at the current version
            try:
                row.Size=os.path.getsize(tmp_path)/(1024**2)
                pages=GetPdfPageCount(tmp_path)
                if pages is not None:
                    row.Pages=pages
            except Exception:
                pass
            return True
        except Exception as e:
            LogError(f"Re-stamp of sub-page file '{fname}' failed: {e}")
            return False
        finally:
            try:
                os.remove(tmp_path)
            except Exception:
                pass

    # ------------------
    # Regenerate the sub-page in parent_dir/sp_folder (whose owning con instance is owning_con): re-stamp each of
    # its PDFs' headers/metadata, do the same for every sub-page nested below it -- to any depth -- and re-point
    # its index.html (breadcrumb, title, the button back to the con) and upload it with the re-stamped sizes.
    # owning_con stays the top con all the way down (every sub-page links back to that con, not its immediate
    # parent, which is the existing convention). Returns a list of what could not be done (empty if all OK).
    def _RegenerateSubPage(self, parent_dir: str, owning_con: str, sp_folder: str, sp_display: str, pm=None, onlyStale: bool=False) -> list[str]:
        problems: list[str]=[]
        ctl=self._bringCtl      # bring-up-to-date progress controller, or None in ordinary flows (rename, etc.)
        sp_dir=f"{parent_dir}/{sp_folder}"
        where=sp_dir.lstrip("/")
        skipped=0
        try:
            ci=ConInstance(parent_dir, self._seriesname, sp_folder)
            if not ci.Download():
                return [f"The sub-page {where} could not be read"]
            ci.IsSubPage=True
            ci.RootSeriesName=self._rootSeriesName
            ci.RootConName=owning_con
            for row in ci.ConInstanceRows:
                if row.IsSubPageRow and row.SiteFilename.strip():
                    # A sub-page nested below this one: recurse all the way down.
                    subp=self._RegenerateSubPage(sp_dir, owning_con, row.SiteFilename.strip(), row.DisplayTitle.strip(), pm, onlyStale)
                    problems.extend(subp)
                    if not subp and not (ctl is not None and ctl.QuitRequested):   # don't claim a sub-page finished if we quit mid-way
                        row.DoneCipVersion=CIP_FORMAT_VERSION
                        row.DonePdfVersion=PDF_HEADER_VERSION
                    if ctl is not None and ctl.QuitRequested:
                        break
                elif not row.IsTextRow and not row.IsLinkRow and not row.IsSubPageRow and ExtensionMatches(row.SiteFilename, ".pdf"):
                    if onlyStale and row.HeaderVersion >= PDF_HEADER_VERSION:
                        skipped+=1
                        continue        # already at the current header version
                    if not self._RestampSubPagePdf(row, sp_dir, owning_con, sp_display, pm=pm):
                        problems.append(f"The header of {where}/{row.SiteFilename} could not be updated")
                    elif ctl is not None:
                        ctl.LogItem(f"{where}/{row.SiteFilename}")
                    if ctl is not None and ctl.Checkpoint():    # finished this PDF; now honor a Pause/Quit
                        break
            if ctl is not None and skipped > 0:
                ctl.LogItem(f"  ({skipped} PDF(s) on {where} were already up to date)")
            if not ci.Upload(sp_folder):
                problems.append(f"The sub-page {where} could not be uploaded")
        except Exception as e:
            LogError(f"Could not regenerate sub-page '{where}': {e}")
            problems.append(f"The sub-page {where} could not be updated: {e}")
        return problems

    # ------------------
    # Regenerate this con instance completely: re-stamp the header/metadata of each of its PDFs, do the same for
    # each of its sub-pages (and regenerate them), then upload its own index.html again. This is what makes a
    # convention's pages and PDFs carry a new location after its series directory has been renamed. Nothing is
    # asked and no file rows are added or removed. Returns a list of what could not be done (empty if all OK).
    def RegeneratePageAndPdfHeaders(self, pm, onlyStale: bool=False) -> list[str]:
        problems: list[str]=[]
        ctl=self._bringCtl      # bring-up-to-date progress controller, or None in ordinary flows (rename, etc.)
        serverdir=f"{self._FTPbasedir}/{self.Conname}"
        where=serverdir.lstrip("/")
        remaining=sum(1 for r in self.Datasource.Rows
                      if not r.IsTextRow and not r.IsLinkRow and not r.IsSubPageRow and ExtensionMatches(r.SiteFilename, ".pdf"))
        skipped=0
        if ctl is not None:
            ctl.SetPdfsRemaining(remaining)
        for r in self.Datasource.Rows:
            if r.IsTextRow or r.IsLinkRow:
                continue
            if r.IsSubPageRow:
                if r.SiteFilename.strip():
                    subp=self._RegenerateSubPage(serverdir, self.Conname, r.SiteFilename.strip(), r.DisplayTitle.strip(), pm, onlyStale)
                    problems.extend(subp)
                    if not subp and not (ctl is not None and ctl.QuitRequested):   # don't claim a sub-page finished if we quit mid-way
                        r.DoneCipVersion=CIP_FORMAT_VERSION
                        r.DonePdfVersion=PDF_HEADER_VERSION
                    if ctl is not None and ctl.QuitRequested:
                        break
            elif ExtensionMatches(r.SiteFilename, ".pdf"):
                if onlyStale and r.HeaderVersion >= PDF_HEADER_VERSION:
                    skipped+=1
                    remaining-=1
                    if ctl is not None:
                        ctl.SetPdfsRemaining(remaining)
                    continue        # already at the current header version -- don't re-stamp
                if self.RegeneratePdfHeaderForRow(r, serverdir, pm):
                    problems.append(f"The header of {self.Conname}/{r.SiteFilename} could not be updated")
                elif ctl is not None:
                    ctl.LogItem(f"{where}/{r.SiteFilename}")
                remaining-=1
                if ctl is not None:
                    ctl.SetPdfsRemaining(remaining)
                if ctl is not None and ctl.Checkpoint():    # finished this PDF; now honor a Pause/Quit
                    break

        if ctl is not None and skipped > 0:
            ctl.LogItem(f"  ({skipped} PDF(s) in {self.Conname} were already up to date)")
        pm.Update(f"Updating {self.Conname}/index.html")
        ci=ConInstance(self._FTPbasedir, self._seriesname, self.Conname)
        ci.Toptext=self.topText.GetValue()
        ci.Credits=self.tCredits.GetValue()
        ci.PrevConInstanceName=self.PrevConInstanceName
        ci.NextConInstanceName=self.NextConInstanceName
        ci.ConInstanceRows=self.Datasource.Rows
        if not ci.Upload(self.Conname):
            problems.append(f"The page of {self.Conname} could not be uploaded")
        elif ctl is not None:
            ctl.LogItem(f"Saved CIP {self.Conname}")
        return problems

    # ------------------
    # The (CIP-format, PDF-header) versions this page (a con instance, or a sub-page -- the shape is the same)
    # can be certified complete at right now, for the roll-up marker its parent keeps for it. Call it right after
    # an upload (so the page's CIP format is current); see _CertifyRows. Used only to RAISE a marker, never lower.
    def RollupDoneVersions(self) -> tuple[int, int]:
        return _CertifyRows(self.Datasource.Rows)

    # ------------------
    # Copy a sub-page row's whole folder into the target con (server-side copy of every file, auto-renaming the
    # folder on a collision), then re-point the copied sub-page's index.html at its new parent con AND re-stamp
    # each of its PDFs' headers/metadata for that new parent. Does NOT delete the source folder. Returns the
    # sub-page row to add to the target page, or None on failure.
    def _CopySubPageToCon(self, r, src_dir: str, tgt_dir: str, tgt_folder: str, existing: set):
        spfolder=r.SiteFilename.strip()
        if not spfolder:
            return None
        sp_display=r.DisplayTitle.strip()
        newfolder=self._UniqueNameInDir(spfolder, existing)
        src_sp=f"{src_dir}/{spfolder}"
        tgt_sp=f"{tgt_dir}/{newfolder}"
        files=FTP().Nlst(src_sp)
        if not files:
            LogError(f"Move to con: sub-page '{src_sp}' is empty or missing")
            return None
        for f in files:
            if not FTP().CopyAndRenameFile(src_sp, f, tgt_sp, Create=True):
                LogError(f"Move to con: could not copy sub-page file '{f}' to '{tgt_sp}'")
                return None
        # Re-stamp the copied sub-page's PDFs for the new parent, and re-point its index.html (breadcrumb/title/
        # the button back to the con) at the new parent.
        for problem in self._RegenerateSubPage(tgt_dir, tgt_folder, newfolder, sp_display):    # owning con = its folder, as for a con's own sub-pages
            LogError(f"Move to con: {problem}")
        nr=r.Copy()
        nr.SiteFilename=newfolder
        return nr

    # ------------------
    # Append the moved rows (files, text headings, external links, sub-pages -- each keeping its type) to the
    # target con's index.html: download it, append, re-upload.
    def _AppendRowsToCon(self, tgt_folder: str, movedRows: list) -> bool:
        ci=ConInstance(self._FTPbasedir, self._seriesname, tgt_folder)
        if not ci.Download():
            LogError(f"Move to con: could not download '{tgt_folder}' to update it")
            return False
        for r in movedRows:
            nr=ConInstanceRow()
            nr.DisplayTitle=r.DisplayTitle
            nr.SiteFilename=r.SiteFilename
            nr.Notes=r.Notes
            nr.Size=r.Size
            nr.Pages=r.Pages
            nr.IsTextRow=r.IsTextRow
            nr.IsLinkRow=r.IsLinkRow
            nr.IsSubPageRow=r.IsSubPageRow
            ci.ConInstanceRows.append(nr)
        return ci.Upload(tgt_folder)

    def OnPopupPublications(self, event):
        self.InsertTextRow()
        self.Datasource.Rows[self._PopupInsertTextRow_RowNumber][0]="Publications"
        # Log("OnPopupPublications(): About to refresh")
        self.RefreshWindow()

    def OnPopuplMiscellaneous(self, event):
        self.InsertTextRow()
        self.Datasource.Rows[self._PopupInsertTextRow_RowNumber][0]="Miscellaneous"
        # Log("OnPopupMiscellaneous(): About to refresh")
        self.RefreshWindow()

    def OnPopupNewsletter(self, event):
        self.InsertTextRow()
        self.Datasource.Rows[self._PopupInsertTextRow_RowNumber][0]="Newsletter"
        # Log("OnPopupNewsletter(): About to refresh")
        self.RefreshWindow()

    def OnPopupPhotosAndVideo(self, event):
        self.InsertTextRow()
        self.Datasource.Rows[self._PopupInsertTextRow_RowNumber][0]="Photos and Videos"
        # Log("OnPopupPhotosAndVideo(): About to refresh")
        self.RefreshWindow()

    def OnPopupConventionReports(self, event):
        self.InsertTextRow()
        self.Datasource.Rows[self._PopupInsertTextRow_RowNumber][0]="Convention Reports"
        # Log("OnPopupConventionReports(): About to refresh")
        self.RefreshWindow()

    def OnPopupWSFSstuff(self, event):
        self.InsertTextRow()
        self.Datasource.Rows[self._PopupInsertTextRow_RowNumber][0]="WSFS, Hugos, Site Selection"
        self.RefreshWindow()

    def OnPopupBidding(self, event):
        self.InsertTextRow()
        self.Datasource.Rows[self._PopupInsertTextRow_RowNumber][0]="Bidding"
        self.RefreshWindow()

    # -------------------
    def OnKeyDown(self, event):
        self._grid.OnKeyDown(event)
        self.UpdateNeedsSavingFlag()

    # -------------------
    def OnKeyUp(self, event):
        self._grid.OnKeyUp(event)

    # ------------------
    def OnPopupCopy(self, event):
        self._grid.OnPopupCopy(event)

    # ------------------
    def OnPopupPaste(self, event):
        self._grid.OnPopupPaste(event)
        # Log("OnPopupPaste(): About to refresh")
        self.RefreshWindow()

    # ------------------
    def OnPopupInsertText(self, event):
        self.InsertTextRow()
        # Log("OnPopupInsertText(): About to refresh")
        self.RefreshWindow()

    #--------------------
    def InsertTextRow(self):
        irow=self._grid.clickedRow
        if irow > self.Datasource.NumRows:
            self._grid.ExpandDataSourceToInclude(irow, 0)  # If we're inserting past the end of the datasource, insert empty rows as necessary to fill in between
        self._grid.InsertEmptyRows(irow, 1)  # Insert the new empty row
        self.Datasource.Rows[irow].IsTextRow=True
        self._grid.Grid.SetCellSize(irow, 0, 1, self._grid.NumCols)
        for icol in range(self._grid.NumCols):
            self._grid.AllowCellEdit(irow, icol)

    # ------------------
    # Insert a link line (a row that is just a link to some other page or file) above the clicked row. The link
    # and its display text are asked for up front -- any form is accepted, including a pasted HTML '<a href=...>'
    # link, whose text is then offered as the display text -- so Cancel leaves the page untouched.
    def OnPopupInsertLink(self, event):
        irow=self._grid.clickedRow
        icol=self._grid.clickedColumn
        if irow == -1 or icol == -1:
            event.Skip()
            return

        with wx.TextEntryDialog(self, "URL:", "Insert a Link line") as dlg:     # (with: destroyed on Cancel, too)
            if dlg.ShowModal() != wx.ID_OK:
                event.Skip()
                return
            url, linktext=_LinkFromPaste(dlg.GetValue())
        if url == "":
            event.Skip()
            return
        with wx.TextEntryDialog(self, "Enter the text to be shown for the link: ", "Insert a Link line", value=linktext or url) as dlg:
            if dlg.ShowModal() != wx.ID_OK:
                event.Skip()
                return
            text=dlg.GetValue().strip() or url

        if irow > self.Datasource.NumRows:
            self._grid.ExpandDataSourceToInclude(irow, 0)   # Insert empty rows into the datasource if necessary to keep things in sync
        self._grid.InsertEmptyRows(irow, 1)     # Insert the new empty row
        row=self.Datasource.Rows[irow]

        # A link row is written to the page from two cells -- the display text (Display Name, col 0) and the
        # foreign URL (Site Name) -- and is displayed that way too, so those are the cells to fill in and allow
        # editing of.
        row.IsLinkRow=True
        row.DisplayTitle=text
        row.SiteFilename=url
        textCol, hrefCol=self.Datasource.TextAndHrefCols
        for icol in (textCol, hrefCol):
            self._grid.AllowCellEdit(irow, icol)

        # Log("OnPopupInsertLink(): About to refresh")
        self.RefreshWindow()

    # ------------------
    # Point a row at a different URL. The new link may be a plain URL, one missing "https://", or a pasted HTML
    # '<a href=...>' link. The row becomes a Link row holding that URL verbatim, keeping its display text. A file
    # already uploaded for the row is left on the server (not deleted); a file not yet uploaded is dropped from
    # the pending changes (the user is asked first).
    def OnPopupReplaceURL(self, event):
        irow=self._grid.clickedRow
        if irow < 0 or irow >= self.Datasource.NumRows:
            return
        row=self.Datasource.Rows[irow]
        if row.IsTextRow or row.IsSubPageRow:
            return
        with _ReplaceURLDialog(self, row.SiteFilename, self._PagePublicURL()) as dlg:
            if dlg.ShowModal() != wx.ID_OK:
                return
            url, _=_LinkFromPaste(dlg.GetValue())
        self._SetRowLink(irow, url)

    # ------------------
    # Point a row at one page of a PDF on the web, chosen by browsing: the row becomes a Link row to
    # "<pdf URL>#page=N", keeping its display text, exactly as Replace URL would make it.
    def OnPopupLinkToPdfPage(self, event):
        irow=self._grid.clickedRow
        if irow < 0 or irow >= self.Datasource.NumRows:
            return
        row=self.Datasource.Rows[irow]
        if row.IsTextRow or row.IsSubPageRow:
            return
        startURL=Settings().Get("PDF page picker start URL", default="") or DEFAULT_START_URL
        with PdfPagePickerDialog(self, startURL) as dlg:
            if dlg.ShowModal() != wx.ID_OK:
                return
            url=dlg.Result
        self._SetRowLink(irow, url)

    # Make row irow a Link row holding url verbatim (keeping its display text). Shared by Replace URL and
    # Link to PDF Page.
    def _SetRowLink(self, irow: int, url: str) -> None:
        row=self.Datasource.Rows[irow]
        if url == "" or url == row.SiteFilename.strip():
            return

        # If the row still has a local file waiting to be uploaded, replacing it with a link means that upload
        # won't happen -- confirm before discarding it. (A file already on the server is simply left there.)
        pending=any(d.Verb in ("add", "replace") and d.Con is row for d in self.conInstanceDeltaTracker.Deltas)
        if pending:
            if wx.ID_YES != wxMessageBox(f"This row's file '{row.SourceFilename}' has not been uploaded yet. Replace the "
                                         f"row with a link and discard that pending upload?", style=wx.YES_NO|wx.NO_DEFAULT):
                return
        self.conInstanceDeltaTracker.Forget(row)    # drop any pending add/replace/rename for this row

        row.IsLinkRow=True
        row.SiteFilename=url
        row.SourcePathname=""       # no local file to upload any more
        textCol, hrefCol=self.Datasource.TextAndHrefCols
        for icol in (textCol, hrefCol):
            self._grid.AllowCellEdit(irow, icol)
        self.RefreshWindow()

    # ------------------
    def OnPopupAllowEditCell(self, event):
        # Append a (row, col) tuple. This only lives for the life of this instance.
        self._grid.AllowCellEdit(self._grid.clickedRow, self._grid.clickedColumn)
        # Log("OnPopupAllowEditCell(): About to refresh")
        self.RefreshWindow()

    # ------------------
    def OnPopupAddFiles(self, event):
        self.AddFiles(self._seriesname)

    # ------------------
    def OnPopupDeleteRow(self, event):
        # Act on the selection only when the right-click lands inside it; otherwise on just the clicked row.
        clicked=self._grid.clickedRow
        if self._grid.HasSelection():
            top, left, bottom, right=self._grid.LocateSelection()
            if not (top <= clicked <= bottom):
                top=bottom=clicked
        else:
            top=bottom=clicked
        nrows=self.Datasource.NumRows
        if top >= nrows:        # the click/selection is in the blank padding below the data -- nothing to delete
            return
        if bottom >= nrows:
            bottom=nrows-1

        self._grid.Grid.ClearSelection()

        for row in self.Datasource.Rows[top:bottom+1]:
            self.conInstanceDeltaTracker.Delete(row)
        self._grid.DeleteRows(top, bottom-top+1)
        # Log("OnPopupDeleteRow(): About to refresh")
        self.RefreshWindow()


    # ------------------
    # The grid's contents have changed.  Update the Datasource and record a Delta if needed
    def OnGridCellChanged(self, event):
        row=event.GetRow()
        col=event.GetCol()
        if row >= self.Datasource.NumRows:    # Ignore (and thus reject) data entry beyond the last Datasource row.  (Rows must be added using AddFiles or new Text Line, etc)
            event.Veto()
            return

        # Handle the column "Site Name" specially
        if self.Datasource.ColHeaders[col] == "Site Name":    # Editing the filename on the Conpubs site
            originalfname=self.Datasource[row][col]
            _, oext=os.path.splitext(originalfname)
            self._grid.OnGridCellChanged(event)

            # If this is a Link line, then Site Name is the foreign URL and user has full control over it.
            # Everything else needs to run through some checks
            if not self.Datasource[row].IsLinkRow:
                newfname=self.Datasource[row][col]
                # The file extension is never editable here, but the name itself may contain dots (e.g.
                # "Program 2.5"). Keep the original extension as a fixed suffix rather than splitting the new
                # name at its last dot (which dropped everything after it).
                if oext and not newfname.lower().endswith(oext.lower()):
                    newfname=newfname+oext
                self.Datasource[row][col]=newfname
                # Log("OnGridCellChanged(): About to refresh #1")
                self.RefreshWindow()

                if originalfname != newfname:
                    self.conInstanceDeltaTracker.Rename(self.Datasource.Rows[row], originalfname)
                return

        # All other columns
        self._grid.OnGridCellChanged(event)
        textCol, hrefCol=self.Datasource.TextAndHrefCols
        if self.Datasource.Rows[row].IsLinkRow and col == hrefCol:
            # We do some fiddling with the incoming URLs
            if not self.Datasource.Rows[row].SiteFilename.lower().startswith("http"):
                self.Datasource[row][col]=f"https://{self.Datasource.Rows[row].SiteFilename}"
        # Log("OnGridCellChanged(): About to refresh #2")
        self.RefreshWindow()

    # ------------------
    def OnGridEditorShown(self, event):
        self._grid.OnGridEditorShown(event)

    # ------------------
    def OnTextConInstanceName(self, event):
        self.RefreshWindow(DontRefreshGrid=True)

    # ------------------
    def OnTextConInstanceNameKeyUp(self, event):
        self.ConInstanceFancyURL=f"fancyclopedia.org/{WikiPagenameToWikiUrlname(self.tConInstanceName.GetValue().strip())}"
        self.RefreshWindow(DontRefreshGrid=True)

    # ------------------
    def OnTextConInstanceFancyURL(self, event):
        self.RefreshWindow(DontRefreshGrid=True)

    # ------------------
    def OnTopTextComments(self, event):
        self.RefreshWindow(DontRefreshGrid=True)

    # ------------------
    def OnTextConInstanceCredits(self, event):
        self.RefreshWindow(DontRefreshGrid=True)

    #------------------
    def RefreshWindow(self, DontRefreshGrid: bool=False) -> None:
        # Log(f"ConInstanceFrame.RefreshWindow({DontRefreshGrid=}) called from {inspect.stack()[2][3]}  called from {inspect.stack()[3][3]}  called from {inspect.stack()[4][3]}")
        if not DontRefreshGrid:
            self._grid.RefreshWxGridFromDatasource()
        self.UpdateNeedsSavingFlag()

