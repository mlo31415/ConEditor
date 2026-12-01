from __future__ import annotations

import html
import re
import time
import wx, wx.grid
from urllib.parse import quote, unquote
from datetime import datetime

from GenConSeriesFrame import GenConSeriesFrame
from GenExtrasDialog import GenExtrasDialog
from FTP import FTP
from ConInstanceDeltaTracker import UpdateFTPLog
from ConEditorHelpers import FetchConSeriesFromFancy
from ConSeries import ConSeries, Con
from ConInstance import ConInstance, IsTestSeries, AddNoindex
from WxDataGrid import DataGrid, IsEditable
from ConInstanceFrame import ConInstanceDialogClass, PDF_HEADER_VERSION, CIP_FORMAT_VERSION
from BringUpToDateProgress import BringUpToDateProgress
from Settings import Settings

from HelpersPackage import SubstituteHTML, FormatLink, FindBracketedText2, WikiPagenameToWikiUrlname, RemoveAccents, RemoveAllHTMLTags
from HelpersPackage import PyiResourcePath, MessageBox, ExtractTrailingSequenceNumber, ExtensionMatches, Int0
from WxHelpers import ModalDialogManager, ProgressMessage2, OnCloseHandling3, MessageBoxInput, wxMessageDialogInput, wxMessageBox, SetWindowIcon
from Log import Log, LogError
from FanzineDateTime import FanzineDateRange


# Escape a Con Series cell for HTML but let a strikeout (<s>...</s>) through, so a date, locale, or GoH
# can be struck out (e.g. to mark superseded/cancelled info). Everything else stays escaped, so a stray
# "&" or "<" in real content remains safe. (The Dates column is already emitted unescaped.)
def _EscapeAllowStrikeout(s: str) -> str:
    return re.sub(r"&lt;(/?s)&gt;", r"<\1>", html.escape(s), flags=re.IGNORECASE)


# The version of the con-series-page format (what UploadConSeries produces from the template). Bump this when
# that changes; a site-wide bring-up-to-date walk then re-uploads every series page (cheap). The main con page
# records, per series, the (CSP, CIP, PDF) versions that whole series was last fully verified at.
CSP_FORMAT_VERSION: int=1


# ===================================================================================================
# Helpers for "Fill Missing Info from Fancy" -- pure functions (no wx) so they can be unit-tested.

# Generational/honorific suffixes that are not part of a surname.
_NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v", "phd", "md", "esq"}
# Toastmaster role markers -- a GoH cell entry with this role is dropped, never added to the GoH list.
_TM_RE = re.compile(r"toast\s*m(aster|istress)|\bt\.?\s*m\.?\b", re.IGNORECASE)


def _Levenshtein(a: str, b: str) -> int:
    if a == b: return 0
    if not a: return len(b)
    if not b: return len(a)
    prev=list(range(len(b)+1))
    for i, ca in enumerate(a, 1):
        cur=[i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j]+1, cur[j-1]+1, prev[j-1]+(ca != cb)))
        prev=cur
    return prev[-1]


def _NameNorm(s: str) -> str:
    # lowercase, strip accents, keep only letters/digits, so "Smith-Jones" == "Smith Jones" == "smithjones"
    return re.sub(r"[^a-z0-9]", "", RemoveAccents(s).lower())


def _SurnameKeys(name: str) -> set:
    # Candidate surname keys: the last name token, plus (last two tokens joined) to catch a two-word /
    # hyphenated surname written without the hyphen. Generational suffixes (Jr, II, ...) are dropped first.
    toks=[t for t in re.split(r"\s+", name.strip()) if t]
    while toks and re.sub(r"[.,]", "", toks[-1]).lower() in _NAME_SUFFIXES:
        toks.pop()
    keys=set()
    if toks:
        keys.add(_NameNorm(toks[-1]))
        if len(toks) >= 2:
            keys.add(_NameNorm(toks[-2]+toks[-1]))
    keys.discard("")
    return keys


def _NamesProbablySame(a: str, b: str) -> bool:
    # Permissive surname match: equal key, one a prefix of the other (>=4 chars), or a small edit distance.
    for x in _SurnameKeys(a):
        for y in _SurnameKeys(b):
            if x == y:
                return True
            if min(len(x), len(y)) >= 4 and (x.startswith(y) or y.startswith(x)):
                return True
            if _Levenshtein(x, y) <= (2 if max(len(x), len(y)) >= 7 else 1):
                return True
    return False


def _ParseGoHNames(s: str) -> list[str]:
    # Split a GoH cell into bare person names. Role labels ("GoH:", "Fan GoH:", "Name (Toastmaster)", ...)
    # are stripped; anyone whose role is toastmaster (or "TM") is dropped entirely.
    if not s:
        return []
    s=html.unescape(s).replace("&amp;", "&")
    out=[]
    for seg in re.split(r",|;|/|&|\band\b", s):
        seg=seg.strip()
        if not seg:
            continue
        role=""
        m=re.match(r"^(.*?)\s*\(([^)]*)\)\s*$", seg)              # "Name (Role)"
        if m: seg, role = m.group(1).strip(), m.group(2).strip()
        m=re.match(r"^([^:]+):\s*(.+)$", seg)                     # "Role: Name" (a colon never appears in a name)
        if m: role, seg = (role+" "+m.group(1)).strip(), m.group(2).strip()
        m=re.match(r"^(toast\s*master|toast\s*mistress|fan guest of honou?r|guest of honou?r|fan goh|goh)\s+(.+)$", seg, re.IGNORECASE)
        if m: role, seg = (role+" "+m.group(1)).strip(), m.group(2).strip()   # leading role word, no punctuation
        if _TM_RE.search(role) or _TM_RE.search(seg):
            continue                                             # toastmaster -> leave off the GoH list
        seg=seg.strip(" .,")
        if seg:
            out.append(seg)
    return out


def _MergeGoHs(cp: str, fancy: str) -> tuple[str, bool]:
    # Append Fancy GoHs whose surname has no permissive match among the conpubs GoHs (or already-added).
    # Existing conpubs entries are never removed or reordered. Returns (newGoHs, changed).
    cp=cp or ""
    cp_names=_ParseGoHNames(cp)
    additions=[]
    for fn in _ParseGoHNames(fancy):
        if not any(_NamesProbablySame(fn, cn) for cn in cp_names) and \
           not any(_NamesProbablySame(fn, an) for an in additions):
            additions.append(fn)
    if not additions:
        return cp, False
    base=cp.strip()
    return base+(", " if base else "")+", ".join(additions), True


def _MergeDate(cp, fancy):
    # Return (new_FanzineDateRange_or_None, conflict_bool). new is set when conpubs should be filled/replaced.
    if fancy is None or fancy.IsEmpty():
        return None, False
    if cp is None or cp.IsEmpty():
        nr=FanzineDateRange(); nr.Copy(fancy); return nr, False           # fill an empty conpubs date
    cps=cp.StartDate
    if cps.Day:                                                           # conpubs already has a full date (a day)
        return None, (cp != fancy)                                        # never overwrite; flag only if it differs
    fy={fancy.StartDate.Year, fancy.EndDate.Year}
    fm={fancy.StartDate.MonthNum, fancy.EndDate.MonthNum}                 # MonthNum is None when absent
    if cps.Year not in fy:
        return None, True                                                 # year disagreement
    if cps.MonthNum is not None and cps.MonthNum not in fm:
        return None, True                                                 # month disagreement
    nr=FanzineDateRange(); nr.Copy(fancy); return nr, False               # consistent + less precise -> replace


def _CompressConRuns(names: list[str]) -> str:
    # Collapse consecutive numbered cons ("Boskone 23".."Boskone 32" -> "Boskone 23-Boskone 32"). Handles
    # Roman numerals via ExtractTrailingSequenceNumber. Cons without a clean trailing number list individually.
    items=[]
    for n in names:
        pre, vol, num, suf = ExtractTrailingSequenceNumber(n)
        if num and str(num).isdigit() and not vol:    # (the helper duplicates the number into 'suf', so ignore suf)
            items.append((pre.strip().lower(), int(num), n))
        else:
            items.append((None, None, n))
    numbered=sorted((x for x in items if x[0] is not None), key=lambda x: (x[0], x[1]))
    others=[x[2] for x in items if x[0] is None]
    out=[]
    i=0
    while i < len(numbered):
        j=i
        while j+1 < len(numbered) and numbered[j+1][0] == numbered[i][0] and numbered[j+1][1] == numbered[j][1]+1:
            j+=1
        out.append(numbered[i][2] if j == i else f"{numbered[i][2]}-{numbered[j][2]}")
        i=j+1
    return ", ".join(out+others)


# Grid columns whose contents come from Fancyclopedia 3 (used by "Update from Fancy 3"). The Display Name is
# the match key, not something to fill; Extras has no Fancy equivalent.
_FANCY_COLS={2: "Dates", 3: "Locale", 4: "GoHs"}

# Normalized form for a "significant difference" test: ignore case, accents, punctuation and ordering, so
# "Smith, Jones" == "jones smith" and "April 12-14, 2019" == "2019 12 14 april".
def _NormCell(s: str) -> str:
    return " ".join(sorted(re.findall(r"[a-z0-9]+", RemoveAccents(s or "").lower())))


#####################################################################################
# A small dialog to edit the three "Extras" fields of a con series row: the Special Link (a link that
# replaces the default Display Name/index.html), the Special Text (an alternate name shown in parens),
# and free-form Notes/Other.
# The dialog's UI is defined in ExtrasDialog.fbp and generated into GenExtrasDialog (do not hand-edit that
# file -- edit the .fbp in wxFormBuilder and regenerate). This subclass adds only the behaviour: seed the
# three fields and expose their trimmed values.
class ExtrasDialog(GenExtrasDialog):
    def __init__(self, parent, specialLink: str, specialText: str, notes: str):
        super().__init__(parent)
        self.m_textSpecialLink.SetValue(specialLink)
        self.m_textSpecialText.SetValue(specialText)
        self.m_textNotes.SetValue(notes)

    @property
    def SpecialLink(self) -> str:
        return self.m_textSpecialLink.GetValue().strip()
    @property
    def SpecialText(self) -> str:
        return self.m_textSpecialText.GetValue().strip()
    @property
    def Notes(self) -> str:
        return self.m_textNotes.GetValue().strip()


#####################################################################################
class ConSeriesFrame(GenConSeriesFrame):
    def __init__(self, basedirFTP: str, conseriesname: str, conserieslist: list[str], show: bool=True) -> None:
        GenConSeriesFrame.__init__(self, None)
        SetWindowIcon(self, PyiResourcePath("ConEditor.ico"))

        self._basedirectoryFTP: str=basedirFTP
        Log(f"ConSeriesFrame: {self._basedirectoryFTP=}", Flush=True)

        self._fancydownloadfailed: bool=False       # If a download from Fancyclopedia was attempted, did it fail? (This will be used to generate the return code)
        self._signature: int=0

        self._isNewSeriesPage=False     # Must be overridden after class is instantiated if needed

        # Names of cons whose prev/next buttons are stale because a neighbour was unlinked or deleted from the list.
        # They are regenerated only when the series page itself is uploaded, so the live con pages never disagree
        # with the live series page (and closing without uploading changes nothing on the server).
        self._navPending: set[str]=set()

        # Set up the grid (with a per-cell hook that tints cross-link rows so they stand out)
        self._grid: DataGrid=DataGrid(self.gRowGrid, ColorSingleCellByValue=self._TintCrossLinkRow)
        self.Datasource=ConSeries()

        self._grid.HideRowLabels()

        # "Update from Fancy 3" RMB item: pull missing info (and whole missing cons) from this series'
        # Fancyclopedia 3 page, and flag significant differences in the selected cells (see
        # OnPopupUpdateFromFancy). Added in code rather than in the generated GenConSeriesFrame.py.
        self.m_popupUpdateFromFancy=wx.MenuItem(self.m_GridPopup, wx.ID_ANY, "Update from Fancy 3", wx.EmptyString, wx.ITEM_NORMAL)
        self.m_GridPopup.Append(self.m_popupUpdateFromFancy)
        self.Bind(wx.EVT_MENU, self.OnPopupUpdateFromFancy, id=self.m_popupUpdateFromFancy.GetId())

        # "Bring up to date" RMB item: bring the selected convention(s) fully up to date -- re-stamp any out-of-date
        # PDF headers (and those of their sub-pages), regenerate the pages, and record the roll-up markers -- so a
        # site-wide run can later skip them. Only out-of-date work is done, so a con already current is a no-op.
        self.m_popupBringUpToDate=wx.MenuItem(self.m_GridPopup, wx.ID_ANY, "Bring up to date", wx.EmptyString, wx.ITEM_NORMAL)
        self.m_GridPopup.Append(self.m_popupBringUpToDate)
        self.Bind(wx.EVT_MENU, self.OnPopupBringConUpToDate, id=self.m_popupBringUpToDate.GetId())

        # "Bring whole series up to date" RMB item: the same, applied to every created convention in this series.
        self.m_popupBringSeriesUpToDate=wx.MenuItem(self.m_GridPopup, wx.ID_ANY, "Bring whole series up to date", wx.EmptyString, wx.ITEM_NORMAL)
        self.m_GridPopup.Append(self.m_popupBringSeriesUpToDate)
        self.Bind(wx.EVT_MENU, self.OnPopupBringSeriesUpToDate, id=self.m_popupBringSeriesUpToDate.GetId())

        # Show a tooltip over a cross-link row's Display Name/Extras cells naming the series + con it links to.
        self.gRowGrid.GetGridWindow().Bind(wx.EVT_MOTION, self.OnGridMotion)

        if len(conseriesname) == 0:
            with wx.TextEntryDialog(None, "Please enter the name of the Convention Series you wish to create.", "Enter Convention Series name") as dlg:     # (with: destroyed on Cancel, too)
                if dlg.ShowModal() != wx.ID_OK or len(dlg.GetValue().strip()) == 0:
                    return
                conseriesname=dlg.GetValue()

        self.Seriesname=conseriesname
        self._conserieslist=conserieslist

        val=Settings().Get("ConSeriesFramePage:Show empty", default=0)      # Default is to show empty slots
        self.m_radioBoxShowEmpty.SetSelection(val)

        # Download the convention series from the FTP server
        self.DownloadConSeries(conseriesname)
        Log(f"ConSeriesFrame.__init__: self.DownloadConSeries() has run", Flush=True)
        self._uploaded=False    # Set to true if the con series was uploaded to the website

        self.SetEscapeId(wx.ID_CANCEL)

        # The series name and its Fancyclopedia URL are shown for reference but not edited here. The name
        # determines the server directory, and retyping it would silently upload to a NEW directory rather
        # than rename the series (renaming is done from the main list); the Fancy URL is derived from the name
        # on upload, so a typed value would just be ignored. Make both read-only to avoid those traps.
        self.tConSeries.SetEditable(False)
        self.tFancyURL.SetEditable(False)

        self.MarkAsSaved()
        self.RefreshWindow()
        FTP().LoggingOff()
        self.Show(show)


    @property
    def Datasource(self) -> ConSeries:
        return self._Datasource
    @Datasource.setter
    def Datasource(self, val: ConSeries):
        self._Datasource=val
        self._grid.Datasource=val

    # ----------------------------------------------
    # Used to determine if anything has been updated
    def __hash__(self) -> int:
        stuff=self.Seriesname.strip()+self.TextFancyURL.strip()+self.TextComments.strip()+self._basedirectoryFTP.strip()
        return hash(stuff)+self.Datasource.Signature()+hash(self.m_radioBoxShowEmpty)
    def Signature(self) -> int:
        return self.__hash__()

    def MarkAsSaved(self):     
        self._signature=self.Signature()

    def NeedsSaving(self) -> bool:     
        return self._signature != self.Signature()

    def UpdateNeedsSavingFlag(self):
        s=self.Title.removesuffix(" *") # Remove any existing Needs Saving marker
        if self.NeedsSaving():
            s=s+" *"
        self.Title=s


    @property
    def Seriesname(self) -> str:     
        return self.tConSeries.GetValue().strip()
    @Seriesname.setter
    def Seriesname(self, val: str) -> None:
        self.tConSeries.SetValue(val)

    @property
    def TextComments(self) -> str:     
        return self.tComments.GetValue()
    @TextComments.setter
    def TextComments(self, val: str) -> None:
        self.tComments.SetValue(val)

    @property
    def TextFancyURL(self) -> str:     
        return self.tFancyURL.GetValue()
    @TextFancyURL.setter
    def TextFancyURL(self, val: str) -> None:
        self.tFancyURL.SetValue(val)


    #------------------
    # Download a ConSeries from Fanac.org
    def DownloadConSeries(self, seriesname) -> bool:      

        # Clear out any old information
        self.Datasource=ConSeries()
        self._loadedFromServer=False    # Was the series page read from the server? (Not for a new series, nor if the read failed.)

        if seriesname is None or len(seriesname) == 0:
            # Nothing to load. Just return.
            return False

        with ModalDialogManager(ProgressMessage2, f"Loading {self.Seriesname}/index.html from fanac.org", parent=self) as pm:
            file=FTP().GetFileAsString("/"+self.Seriesname, "index.html")

            if file is not None:
                if not self.LoadConSeriesFromHTML(file):
                    pm.Update(f"{self.Seriesname} Load Failed", delay=0.5)
                    return False
                self._loadedFromServer=True
            else:
                # Offer to download the data from Fancy 3
                self.Seriesname=seriesname
                resp=wx.MessageBox(f"Do you wish to download the convention series {seriesname} from Fancyclopedia 3?", 'Shortcut', wx.YES|wx.NO|wx.ICON_QUESTION)
                if resp == wx.YES:      # If no, we just present an empty form.
                    self.DownloadConSeriesFromFancy(seriesname)

            if self.TextFancyURL is None or len(self.TextFancyURL) == 0:
                self.TextFancyURL=f"fancyclopedia.org/{WikiPagenameToWikiUrlname(seriesname)}"

            self._grid.MakeTextLinesEditable()
            self.RefreshWindow()
            pm.Update(f"{self.Seriesname} Loaded")
            return True


    #----------------------------------------------------------------------
    # Read a row from an HTML table and output a list of cell contents
    # The input is normally the text bounded by <tr>...</tr>
    # The cells are all the strings delimited by <delim>...</delim>
    @staticmethod
    def ReadTableRow(row: str, delim="td") -> list[str]:
        rest=row
        out=[]
        # Loop while another <delim> cell remains. We can't stop on an empty item, because an *empty* cell
        # (e.g. a blank Location "<td></td>") also returns "" -- stopping there would silently drop every
        # column after it (such as GoHs). So test for a remaining opening tag instead of an empty result.
        while re.search(fr"<{delim}[\s/>]", rest, re.IGNORECASE):
            item, newrest=FindBracketedText2(rest, delim, caseInsensitive=True)
            if newrest == rest:     # nothing consumed (e.g. an unclosed tag): stop rather than loop forever
                break
            rest=newrest
            if f"<{delim}>" in item:    # This corrects for an error in which we have the pattern '<td>xxx<td>yyy</td>' which displays perfectly well
                out.extend(item.split(f"<{delim}>"))
            else:
                out.append(item)

        return out


    #----------------------------
    # Populate the ConSeriesFrame structure
    def LoadConSeriesFromHTML(self, file: str) -> bool:
        # Look for the series name in the header
        head, rest=FindBracketedText2(file, "head", caseInsensitive=True)
        series, _=FindBracketedText2(head, "title", caseInsensitive=True)
        if series == "":
            Log("LoadConSeriesFromHTML() could not find <title>...</title> in <head>...</head>")
            return False
        # (The title is only checked for, not used: the series keeps the name of the directory it was opened
        # from. Taking the name from the title sent every later upload to the wrong directory when the two
        # disagreed -- as they do when a series' directory has been renamed and its page not yet regenerated.)

        # Locate the Fancy 3 reference
        ref, _=FindBracketedText2(rest, "fanac-instance", caseInsensitive=True)
        if ref == "":
            Log(f"DecodeConSeriesHTML(): failed to find the <fanac-instance> tags in the body")
            return False
        m=re.match('<a href="(https://fancyclopedia.org/.*?)">.*?</a>$', ref, re.IGNORECASE)
        if m is None:
            Log(f"DecodeConSeriesHTML(): failed to find the fancyclopedia link in the <fanac-instance> tag in the main table")
            return False
        self.TextFancyURL=RemoveAccents(m.groups()[0])

        self.TextComments, _=FindBracketedText2(rest, "fanac-headertext", caseInsensitive=True)

        # There should only be one table and that contains the list of con instances
        table, _=FindBracketedText2(rest, "fanac-table", caseInsensitive=True)
        if table == "":
            Log(f"DecodeConSeriesHTML(): failed to find the <fanac-table> tags")
            return False

        # Read the table
        # Get the table header and decode the columns
        header, rest=FindBracketedText2(table, "thead", caseInsensitive=True)
        if header == "":
            Log(f"DecodeConSeriesHTML(): failed to find the <thead> tags in the body")
            return False
        # Find the column headings
        headers=ConSeriesFrame.ReadTableRow(header, "th")

        # Now read the rows
        rows=[]
        while True:
            rowtext, rest=FindBracketedText2(rest, "tr", caseInsensitive=True)
            if rowtext == "":
                break
            row=self.ReadTableRow(rowtext)
            if len(row) < len(headers):
                row.extend(" "*(len(headers)-len(row)))
            rows.append(row)

        cons=[]
        for row in rows:
            con=Con()
            for icol, header in enumerate(headers):
                match header:
                    case "Convention":
                        cell=row[icol]
                        # A hidden "<!--d=cip.pdf-->" records how far this con was brought up to date. Read it,
                        # then strip it so ConNameInfoUnpack sees exactly what it wrote (its round-trip is exact).
                        md=re.search(r"<!--d=(\d+)\.(\d+)-->", cell)
                        if md is not None:
                            con.DoneCipVersion=Int0(md.group(1))
                            con.DonePdfVersion=Int0(md.group(2))
                            cell=cell[:md.start()]+cell[md.end():]
                        con.Name, con.URL, con.Extra = self.ConNameInfoUnpack(cell)
                    case "Location":
                        con.Locale=html.unescape(row[icol])
                    case _:
                        con[header]=html.unescape(row[icol]) if isinstance(row[icol], str) else row[icol]

            cons.append(con)
        self.Datasource.Rows=cons

        return True


    #---------------------
    # Unpack a conpubs conname from a con instance convention column  which may include a url, the url's text (a name), and some extra material
    # header is of the form <a href=xxxx>yyyy</a>zzzz
    # Generate the Name, URL and extra columns
    # Reversed by ConNameInfoPack()
    @staticmethod
    def ConNameInfoUnpack(packed: str) -> tuple[str, str, str]:
        name=html.unescape(packed)  # default when there is no <a> tag
        url=""
        extra=""

        m=re.match('<a href=\"?(.*?)\"?>(.*?)</a>(.*)$', packed, re.IGNORECASE)
        if m is not None:
            url=m.groups()[0].strip()
            name=html.unescape(m.groups()[1].strip())
            extra=html.unescape(m.groups()[2].strip())

        # If there is no extra found and if name is of the form "xxx (yyy)", set name=xxx and extra=(yyy)
        if extra == "":
            m=re.match(r"(.*)\((.*)\)$", name)
            if m is not None:
                if len(m.group(2)) > 0:
                    name=m.groups()[0]
                    extra=f"({m.groups()[1]})"

        # Recognize a standard "<dir>/index.html" link and collapse it to "index.html". The href was
        # written as html.escape(RemoveAccents(name))/index.html, so we must compare against the *escaped*
        # form -- and because older saves re-escaped the href on every pass (e.g. "&amp;amp;#x27;"), we
        # fully unescape it first (repeatedly, until stable). Comparing the unescaped href against the
        # unescaped name both stops the re-escaping going forward and repairs already-corrupted rows.
        nurl=url
        while True:
            u=html.unescape(nurl)
            if u == nurl:
                break
            nurl=u
        nurl=unquote(nurl)      # undo %3F/%23 (and any %-encoding) so an encoded standard link is still recognized
        dirpath=RemoveAccents(name)
        if nurl in (f"{dirpath}/index.html", dirpath, f"{name}/index.html", name):
            url="index.html"

        return name, url, extra


    #---------------------
    # Generate the contents of the Convention column from the Name, URL and extra columns
    # Reverse of ConNameInfoUnpack()
    @staticmethod
    def ConNameInfoPack(name: str, url: str, extra: str) -> str:
        ename=html.escape(name)                         # display text: preserve accents
        # href path: strip accents to match the server directory, and percent-encode '?' and '#' (which would
        # otherwise start a query string / fragment and 404). Encode the raw name *before* html.escape so the
        # '#' inside an escaped apostrophe ("&#x27;") is not corrupted.
        dirname=html.escape(RemoveAccents(name).replace("?", "%3F").replace("#", "%23"))
        packed=""
        if url == "":
            packed+=ename
        elif url == "index.html":
            packed+=f'<a href="{dirname}/index.html">{ename}</a>'
        else:
            packed+=f'<a href="{html.escape(url)}">{ename}</a>'
        if extra != "":
            packed+=f" {html.escape(extra)}"

        return packed




    #-------------------
    # Upload a con series page to the location specified in the class
    def UploadConSeries(self) -> bool:       

        # First read in the template
        try:
            with open(PyiResourcePath("Template-ConSeries.html"), encoding='utf-8') as f:
                file=f.read()
        except Exception:
            wx.MessageBox("Can't read 'Template-ConSeries.html'")
            return False

        # Delete any trailing blank rows.  (Blank rows anywhere are as error, but we only silently drop trailing blank rows.)
        # Find the last non-blank row.
        last=None
        for i, row in enumerate(self.Datasource.Rows):
            if len((row.GoHs+row.Locale+row.Name+row.URL).strip()) > 0 or (row.Dates is not None and not row.Dates.IsEmpty()):
                last=i
        # Delete the row or rows following it
        if last is not None and last < self.Datasource.NumRows-1:
            del self.Datasource.Rows[last+1:]

        # Determine if we're missing 100% of the data for the Dates, Location, or GoH columns so we can drop them from the listing
        #TODO: Do we want to add this??

        # Begin generating the file for uploading
        with ModalDialogManager(ProgressMessage2, f"Uploading /{self.Seriesname}/index.html", parent=self) as pm:

            # We want to do substitutions, replacing whatever is there now with the new data
            # The con's name is tagged with <fanac-instance>, the random text with "fanac-headertext"
            link=FormatLink(f"https://fancyclopedia.org/{WikiPagenameToWikiUrlname(self.Seriesname)}", self.Seriesname)
            file=SubstituteHTML(file, "title", self.Seriesname)
            canonical_url=f"https://fanac.org/conpubs/{quote(self.Seriesname, safe='')}/"
            file=file.replace("fanac-meta-url",   canonical_url)
            file=file.replace("fanac-meta-title", f"Publications and documents for {html.escape(self.Seriesname)} — fanac.org")
            if IsTestSeries(self.Seriesname):
                file=AddNoindex(file)

            # Build description: use TextComments if available, otherwise generate
            plain_comments=RemoveAllHTMLTags(self.TextComments).strip() if self.TextComments else ""
            if len(plain_comments) > 200:
                plain_comments=plain_comments[:197]+"..."
            if plain_comments:
                description=f"{plain_comments} — {self.Seriesname} on fanac.org, the Science Fiction Fan History Archive."
            else:
                description=f"{self.Seriesname} science fiction convention series. Publications, program books, and fan history on fanac.org."

            # Keywords: series name, unique locations, standard tags
            locales=list({r.Locale for r in self.Datasource.Rows if r.Locale})
            keywords=", ".join(filter(None,
                [self.Seriesname] + locales +
                ["SF", "Science Fiction", "Convention", "science fiction convention", "fan history", "fanac.org", "fanzine"]))

            file=file.replace("fanac-meta-description", html.escape(description))
            file=file.replace("fanac-meta-keywords",    html.escape(keywords))

            # No per-con-instance JSON-LD here: the structured data for each individual con is carried by
            # that con's own instance page. The series page keeps only the lightweight series-level meta.
            # (Open Graph tags come from the template.)
            file=SubstituteHTML(file, "fanac-instance", link)
            file=SubstituteHTML(file, "fanac-headertext", self.TextComments)

            showempty=self.m_radioBoxShowEmpty.GetSelection() == 0  # Radio button: Show Empty cons?
            hasdates=len([d.Dates for d in self.Datasource.Rows if d.Dates is not None and isinstance(d.Dates, FanzineDateRange) and not d.Dates.IsEmpty()]) > 0
            haslocations=len([d.Locale for d in self.Datasource.Rows if d.Locale is not None and len(d.Locale) > 0]) > 0
            hasgohs=len([d.GoHs for d in self.Datasource.Rows if d.GoHs is not None and len(d.GoHs) > 0]) > 0

            # Now construct the table which we'll then substitute.
            newtable='<table class="table" id="conseriestable">\n'
            newtable+="  <thead>\n"
            newtable+='    <tr id="conseriestable">\n'
            newtable+='      <th scope="col">Convention</th>\n'
            if hasdates:
                newtable+='      <th scope="col">Dates</th>\n'
            if haslocations:
                newtable+='      <th scope="col">Location</th>\n'
            if hasgohs:
                newtable+='      <th scope="col">GoHs</th>\n'
            newtable+='    </tr>\n'
            newtable+='  </thead>\n'
            newtable+='  <tbody>\n'
            for row in self.Datasource.Rows:
                if (row.URL is None or row.URL == "") and (row.Name is None or row.Name == "") and not showempty:    # Skip empty cons?
                    continue
                newtable+="    <tr>\n"

                # Generate the first column from the name, url and extra, with a hidden up-to-date marker in
                # front of it when the con has been verified (invisible; lets a later run skip a current con).
                mark=f"<!--d={row.DoneCipVersion}.{row.DonePdfVersion}-->" if (row.DoneCipVersion or row.DonePdfVersion) else ""
                newtable+=f"    <td>{mark}{ConSeriesFrame.ConNameInfoPack(row.Name, row.URL, row.Extra)}</td>\n"

                # And the rest
                if hasdates:
                    newtable+='      <td>'
                    newtable+=str(row.Dates) if row.Dates is not None else ""
                    newtable+='</td>\n'
                if haslocations:
                    newtable+=f'      <td>{_EscapeAllowStrikeout(row.Locale)}</td>\n'
                if hasgohs:
                    newtable+=f'      <td>{_EscapeAllowStrikeout(row.GoHs)}</td>\n'
                newtable+="    </tr>\n"
            newtable+="    </tbody>\n"
            newtable+="  </table>\n"

            file=SubstituteHTML(file, "fanac-table", newtable)

            file=SubstituteHTML(file, "fanac-date", datetime.now().strftime("%A %B %d, %Y  %I:%M:%S %p")+" EST")

            # Copyright terminal year: replace the template's tagged "26" with the current 2-digit year.
            file=SubstituteHTML(file, "fanac-copyright", datetime.now().strftime("%y"))

            # Now try to FTP the data up to fanac.org
            if self.Seriesname is None or len(self.Seriesname) == 0:
                Log("UploadConSeries: No series name provided")
                return False

            # If there is an old file, save it as a backup.
            if not self._isNewSeriesPage:
                if not FTP().BackupServerFile(f"/{self.Seriesname}/index.html"):
                    Log(f"UploadConSeries: Could not back up server file /{self.Seriesname}/index.html")
                    return False

            if not FTP().PutFileAsString(f"/{self.Seriesname}", "index.html", file, create=True):
                wx.MessageBox("Upload failed")
                return False

            UpdateFTPLog.LogText("Uploaded ConSeries: "+self.Seriesname)

            pm.Update(f"Upload succeeded: /{self.Seriesname}/index.html")

            # Now that the live series page reflects any unlinks/deletes, bring the affected neighbours' nav up to date.
            self._RegeneratePendingNav(pm)
            # Log("UploadConSeries: About to close progress message gadget")
        # Log("UploadConSeries: Finished uploading ConSeries")

        self.MarkAsSaved()      # It was just saved, so unless it's updated again, the dialog can exit without uploading
        self._uploaded=True     # Something's been uploaded
        self.RefreshWindow()

        return True

    #------------------
    # Save a con series object to disk.
    def OnUploadConSeries(self, event):      
        if self.Seriesname is None or len(self.Seriesname) == 0:
            wx.MessageBox("You must supply a convention series name to upload")
            return
        self.UploadConSeries()

    #--------------------------------------------
    # Given the name of the ConSeries, go to fancy 3 and fetch the con series information and fill in a con seres from it.
    def FetchConSeriesFromFancy(self, name, retry: bool=False) -> bool:

        name, cons=FetchConSeriesFromFancy(name, retry=retry)

        if name is None or name == "" or cons is None or len(cons) == 0:
            self._fancydownloadfailed=True
            return False

        self._fancydownloadfailed=False
        self.Datasource.Rows=cons
        self.Seriesname=name

        self.RefreshWindow()
        return True


    #------------------
    # Create a new, empty, con series
    def DownloadConSeriesFromFancy(self, seriesname: str):
        self.Seriesname=seriesname

        with ModalDialogManager(ProgressMessage2, f"Loading {self.Seriesname} from Fancyclopedia 3", parent=self) as pm:
            self.Datasource=ConSeries()
            self.Datasource.Name=self.Seriesname

            ret=self.FetchConSeriesFromFancy(self.Seriesname)
            if not ret:
                return

            self.RefreshWindow()
            pm.Update(f"{self.Seriesname} loaded successfully from Fancyclopedia 3", delay=0.5)


    #------------------
    # "Fill Missing Info from Fancy": download this series' table from Fancyclopedia 3 and use it to fill in
    # MISSING dates, GoHs and locations on the conpubs rows (matched by con name). Non-destructive: an empty
    # field is filled and a too-imprecise date (year, or year+month) is replaced with Fancy's fuller range; a
    # full or conflicting conpubs date is left alone and logged. Changes are in memory only -- the user
    # accepts (and uploads later) or rejects (rolled back here). No FTP writes happen.
    def OnFillMissingFromFancy(self, event):
        if self.Datasource.NumRows == 0:
            return
        with ModalDialogManager(ProgressMessage2, f"Downloading {self.Seriesname} from Fancyclopedia 3", parent=self) as pm:
            fname, fcons = FetchConSeriesFromFancy(self.Seriesname, silent=True)
        if fname is None or not fcons:
            wxMessageBox(f"Could not download '{self.Seriesname}' from Fancyclopedia 3, so nothing was changed.")
            return

        def key(n): return RemoveAccents(n or "").strip().lower()
        fmap={}
        for c in fcons:
            if c.Name.strip():
                fmap.setdefault(key(c.Name), c)   # first Fancy row wins on a duplicate name

        # Snapshot the existing rows + their Dates/GoHs/Locale for rollback. Keep the original row list too,
        # so a rejection can drop any later-year rows we append below (Dates is copied so a replace can't
        # disturb the snapshot).
        orig_rows=self.Datasource.Rows[:]
        snap=[]
        for r in orig_rows:
            d=r.Dates                                   # None/empty (e.g. a blank Dates cell): keep the reference as-is...
            if d is not None and not d.IsEmpty():
                d=FanzineDateRange().Copy(r.Dates)      # ...otherwise snapshot a deep copy (Copy() can't handle an empty range)
            snap.append((r, d, r.GoHs, r.Locale))
        cp_keys={key(r.Name) for r in orig_rows}

        updated=[]   # existing rows whose info we filled
        added=[]     # later-year cons we appended
        conflicts=0
        for r in orig_rows:
            fc=fmap.get(key(r.Name))
            if fc is None:
                continue                          # no matching con on Fancy -> leave this row alone
            changed=False
            newd, conflict=_MergeDate(r.Dates, fc.Dates)
            if conflict:
                conflicts+=1
                LogError(f"FillMissingFromFancy: date conflict for '{r.Name}': conpubs '{r.Dates}' vs Fancy '{fc.Dates}' (left unchanged)")
            if newd is not None:
                r.Dates=newd; changed=True
            newg, gchanged=_MergeGoHs(r.GoHs, fc.GoHs)
            if gchanged:
                r.GoHs=newg; changed=True
            if not (r.Locale or "").strip() and (fc.Locale or "").strip():
                r.Locale=fc.Locale.strip(); changed=True
            if changed:
                updated.append(r.Name)

        # Append Fancy cons for years LATER than anything on conpubs (newer conventions not here yet),
        # created the way a new series is -- unlinked rows seeded from Fancy's name/date/locale/GoHs.
        cp_years=[r.Dates.EndDate.Year for r in orig_rows
                  if r.Dates is not None and not r.Dates.IsEmpty() and r.Dates.EndDate.Year is not None]
        cp_max=max(cp_years) if cp_years else None
        if cp_max is not None:
            for c in fcons:
                if key(c.Name) in cp_keys or c.Dates is None or c.Dates.IsEmpty():
                    continue
                cy=c.Dates.StartDate.Year
                if cy is None or cy <= cp_max:
                    continue                      # not a later year
                d=FanzineDateRange(); d.Copy(c.Dates)
                self.Datasource.Rows.append(Con(Name=c.Name, Locale=(c.Locale or "").strip(),
                                                Dates=d, GoHs=_MergeGoHs("", c.GoHs)[0], URL=""))
                added.append(c.Name)

        self.RefreshWindow()

        changed_names=updated+added
        if not changed_names:
            msg="Nothing to do -- every matched convention already has its dates, GoHs and location, and Fancy has no later years."
            if conflicts:
                msg+=f"\n\n{conflicts} date conflict(s) were logged to the error log."
            wxMessageBox(msg)
            return

        parts=[]
        if updated: parts.append(f"filled in {len(updated)}")
        if added:   parts.append(f"appended {len(added)} new")
        msg="From Fancyclopedia 3, "+" and ".join(parts)+" convention(s):\n\n"+_CompressConRuns(changed_names)
        if conflicts:
            msg+=f"\n\n({conflicts} date conflict(s) logged to the error log; those rows were left unchanged.)"
        msg+="\n\nScroll/resize to review, then Accept to keep these changes or Reject to roll them all back."

        # Stash the rollback state and confirm with a MODELESS dialog, so the grid behind stays scrollable
        # and resizable while the user reviews the changes (a modal box would block the whole event loop).
        self._fillRollback=(orig_rows, snap)
        self._ShowFillConfirmDialog(msg)

    #------------------
    def _ShowFillConfirmDialog(self, msg: str) -> None:
        dlg=wx.Dialog(self, title="Fill Missing Info from Fancy", style=wx.CAPTION | wx.RESIZE_BORDER | wx.STAY_ON_TOP)
        sizer=wx.BoxSizer(wx.VERTICAL)
        st=wx.StaticText(dlg, label=msg)
        st.Wrap(520)
        sizer.Add(st, 0, wx.ALL, 12)
        btns=wx.BoxSizer(wx.HORIZONTAL)
        bAccept=wx.Button(dlg, label="Accept")
        bReject=wx.Button(dlg, label="Reject")
        btns.Add(bAccept, 0, wx.RIGHT, 8)
        btns.Add(bReject, 0)
        sizer.Add(btns, 0, wx.ALL | wx.ALIGN_RIGHT, 12)
        dlg.SetSizerAndFit(sizer)
        bAccept.Bind(wx.EVT_BUTTON, self._OnFillAccept)
        bReject.Bind(wx.EVT_BUTTON, self._OnFillReject)
        dlg.Bind(wx.EVT_CLOSE, self._OnFillReject)   # closing the dialog (X) counts as Reject -- the safe default
        self._fillDialog=dlg
        # Keep mutating actions disabled until the user decides (prevents a second Fill/Upload over un-confirmed changes).
        self.bFillFromFancy.Enabled=False
        self.bUploadConSeries.Enabled=False
        dlg.Show()

    #------------------
    def _OnFillAccept(self, event) -> None:
        self._fillRollback=None                        # keep the applied changes; nothing to undo
        self._CloseFillDialog()
        self.RefreshWindow()

    #------------------
    def _OnFillReject(self, event) -> None:
        rb=getattr(self, "_fillRollback", None)
        if rb is not None:
            orig_rows, snap=rb
            self.Datasource.Rows=orig_rows             # drop any appended rows
            for r, d, g, loc in snap:
                r.Dates=d; r.GoHs=g; r.Locale=loc
        self._fillRollback=None
        self._CloseFillDialog()
        self.RefreshWindow()

    #------------------
    def _CloseFillDialog(self) -> None:
        dlg=getattr(self, "_fillDialog", None)
        if dlg is not None:
            self._fillDialog=None
            dlg.Destroy()


    #------------------
    # The set of (row, col) data cells currently selected in the grid -- gathered from block selections,
    # individually selected cells, and whole selected rows/columns. Used by "Update from Fancy 3".
    def _SelectedCells(self) -> set:
        g=self.gRowGrid
        nr, nc=self.Datasource.NumRows, self.Datasource.NumCols
        cells=set()
        for a, b in zip(g.GetSelectionBlockTopLeft(), g.GetSelectionBlockBottomRight()):
            for r in range(max(0, a.Row), min(nr, b.Row+1)):
                for c in range(max(0, a.Col), min(nc, b.Col+1)):
                    cells.add((r, c))
        for coord in g.GetSelectedCells():
            if 0 <= coord.Row < nr and 0 <= coord.Col < nc:
                cells.add((coord.Row, coord.Col))
        for r in g.GetSelectedRows():
            if 0 <= r < nr:
                cells.update((r, c) for c in range(nc))
        for c in g.GetSelectedCols():
            if 0 <= c < nc:
                cells.update((r, c) for r in range(nr))
        return cells


    #------------------
    # "Update from Fancy 3": fetch this series' Fancyclopedia 3 page and reconcile it with the grid. What it does
    # depends on the selection and where the right-click landed:
    #   (1) One or more existing lines partly/completely selected -> check just those lines against Fancy.
    #   (2) Nothing selected and the click is on an occupied line -> check ALL occupied lines, as if all selected.
    #   (3) Nothing selected and the click is past the last occupied line -> just ADD conventions that are on
    #       Fancy but not yet on this page ("extensions").
    # A linked line (one with a convention page) holds curated data and is never modified. Checking an UNLINKED
    # line fills any blank Dates/Locale/GoHs cell from Fancy automatically and lists any cell that already holds
    # DIFFERENT data in a modeless Accept/Reject popup (old vs proposed). Special case: in (1), an explicitly
    # selected LINKED line whose Fancy convention has newer/other info is left untouched but gets a new UNLINKED
    # line added just below it carrying Fancy's record, for the user to reconcile by hand. (In (2), linked lines
    # are simply skipped -- we don't spawn a duplicate under every linked con.) Changes are in memory only; the
    # user uploads later (or re-downloads to discard).
    def OnPopupUpdateFromFancy(self, event):
        with ModalDialogManager(ProgressMessage2, f"Downloading {self.Seriesname} from Fancyclopedia 3", parent=self) as pm:
            fname, fcons=FetchConSeriesFromFancy(self.Seriesname, silent=True)
        if fname is None or not fcons:
            wxMessageBox(f"Could not download '{self.Seriesname}' from Fancyclopedia 3, so nothing was changed.")
            return

        def key(n): return RemoveAccents(n or "").strip().lower()
        fmap={}
        for fcon in fcons:
            if fcon.Name.strip():
                fmap.setdefault(key(fcon.Name), fcon)       # first Fancy row wins on a duplicate name

        # A line counts as selected if ANY of its cells is selected (partial selection -> whole line).
        nrows=self.Datasource.NumRows
        selectedRows=sorted({r for (r, c) in self._SelectedCells() if 0 <= r < nrows})
        clicked=self._grid.clickedRow

        if selectedRows:
            self._CheckRowsAgainstFancy(selectedRows, fmap, key, addLineForLinked=True)         # (1)
        elif 0 <= clicked < nrows:
            self._CheckRowsAgainstFancy(list(range(nrows)), fmap, key, addLineForLinked=False)  # (2)
        else:
            self._AddMissingConsFromFancy(fcons, key)                                           # (3)


    #------------------
    # The grid value of a Fancy-sourced column (c in _FANCY_COLS), for a Fancy con and for a grid Con.
    @staticmethod
    def _FancyCellValue(fc, c) -> str:
        if c == 2: return str(fc.Dates) if fc.Dates is not None and not fc.Dates.IsEmpty() else ""
        if c == 3: return (fc.Locale or "").strip()
        return (fc.GoHs or "").strip()

    @staticmethod
    def _ConCellValue(con, c) -> str:
        if c == 2: return str(con.Dates) if con.Dates is not None and not con.Dates.IsEmpty() else ""
        if c == 3: return (con.Locale or "").strip()
        return (con.GoHs or "").strip()

    #------------------
    # Does Fancy hold any Dates/Locale/GoHs info that this line lacks or differs on?
    def _FancyHasUpdate(self, con, fc) -> bool:
        for c in _FANCY_COLS:
            cur=self._ConCellValue(con, c)
            fan=self._FancyCellValue(fc, c)
            if fan and (not cur or _NormCell(cur) != _NormCell(fan)):
                return True
        return False

    # Check the given existing lines against their Fancyclopedia 3 convention (matched by name). For an UNLINKED
    # line: fill any blank Dates/Locale/GoHs cell from Fancy automatically, and collect the cells that already
    # hold DIFFERENT data for a modeless Accept/Reject popup (old vs proposed). A LINKED line is never modified;
    # when addLineForLinked is set (an explicit selection) and Fancy has newer/other info for it, a new unlinked
    # line carrying Fancy's record is inserted just below it; otherwise the linked line is skipped.
    def _CheckRowsAgainstFancy(self, rowIndices: list, fmap: dict, key, addLineForLinked: bool) -> None:
        rows=self.Datasource.Rows
        targets=[rows[i] for i in rowIndices]       # capture the Con objects; indices shift as we insert below
        filled=0
        added=0
        eligible=0              # unlinked lines that had a matching Fancy convention (i.e. could be checked)
        skippedLinked=False
        discrepancies=[]
        for con in targets:
            if con.URL.strip():
                if not addLineForLinked:
                    skippedLinked=True
                    continue                          # (2): linked line, curated data -- leave it untouched
                # (1): linked line explicitly selected -- never modify it, but surface Fancy's record as a new
                # unlinked line just below it when Fancy actually has newer/other info.
                fc=fmap.get(key(con.Name))
                if fc is None or not self._FancyHasUpdate(con, fc):
                    continue
                pos=next(k for k, r in enumerate(rows) if r is con)+1
                # Don't stack duplicates on repeated runs: skip if we already added that line right below.
                if (pos < len(rows) and not rows[pos].URL.strip()
                        and key(rows[pos].Name) == key(fc.Name) and not self._FancyHasUpdate(rows[pos], fc)):
                    continue
                nd=None
                if fc.Dates is not None and not fc.Dates.IsEmpty():
                    nd=FanzineDateRange(); nd.Copy(fc.Dates)
                rows.insert(pos, Con(Name=fc.Name, Locale=(fc.Locale or "").strip(),
                                     Dates=nd, GoHs=(fc.GoHs or "").strip(), URL=""))
                added+=1
                continue

            fc=fmap.get(key(con.Name))
            if fc is None:
                continue                                  # no matching convention on Fancy
            eligible+=1
            for c in _FANCY_COLS:
                cur=self._ConCellValue(con, c)
                fan=self._FancyCellValue(fc, c)
                if not fan:
                    continue
                if not cur:                               # blank on the site -> fill it automatically
                    if c == 2:
                        nd=FanzineDateRange(); nd.Copy(fc.Dates); con.Dates=nd
                    elif c == 3:
                        con.Locale=fan
                    else:
                        con.GoHs=fan
                    filled+=1
                elif _NormCell(cur) != _NormCell(fan):    # already holds different data -> ask
                    discrepancies.append((con, c, cur, fan, fc))

        if filled or added:
            self.RefreshWindow()
        if discrepancies:
            self._ShowFancyDiscrepancyDialog(discrepancies)
        elif not (filled or added):
            if eligible == 0 and skippedLinked:
                wxMessageBox("Nothing to do -- those lines link to convention pages, so their data is left unchanged.")
            else:
                wxMessageBox("Nothing to do -- the checked line(s) already match Fancyclopedia 3.")

    #------------------
    # Add conventions that are on Fancyclopedia 3 but not yet on this series page ("extensions"), each inserted so
    # the whole list stays in Fancy's order. Existing lines are left untouched.
    def _AddMissingConsFromFancy(self, fcons: list, key) -> None:
        rows=self.Datasource.Rows
        pos=0
        added=[]
        for f in fcons:
            j=next((i for i, r in enumerate(rows) if key(r.Name) == key(f.Name)), None)
            if j is not None:
                pos=j+1
            else:
                nd=None
                if f.Dates is not None and not f.Dates.IsEmpty():
                    nd=FanzineDateRange(); nd.Copy(f.Dates)
                rows.insert(pos, Con(Name=f.Name, Locale=(f.Locale or "").strip(),
                                     Dates=nd, GoHs=(f.GoHs or "").strip(), URL=""))
                added.append(f.Name)
                pos+=1
        if added:
            self.RefreshWindow()
        else:
            wxMessageBox("Nothing to add -- every convention on Fancyclopedia 3 is already on this page.")


    #------------------
    def _ShowFancyDiscrepancyDialog(self, discrepancies: list) -> None:
        lines=["These cells already hold information that differs from Fancyclopedia 3:", ""]
        for con, c, cur, fan, fc in discrepancies:
            lines.append(f"• {con.Name} — {_FANCY_COLS[c]}:   here \"{cur}\"   vs Fancy \"{fan}\"")
        lines.append("")
        lines.append("Accept to overwrite these cells with Fancy's values, or Reject to keep what's here now.")

        dlg=wx.Dialog(self, title="Update from Fancy 3 — discrepancies", style=wx.CAPTION | wx.RESIZE_BORDER | wx.STAY_ON_TOP)
        sizer=wx.BoxSizer(wx.VERTICAL)
        st=wx.StaticText(dlg, label="\n".join(lines))
        st.Wrap(560)
        sizer.Add(st, 0, wx.ALL, 12)
        btns=wx.BoxSizer(wx.HORIZONTAL)
        bAccept=wx.Button(dlg, label="Accept")
        bReject=wx.Button(dlg, label="Reject")
        btns.Add(bAccept, 0, wx.RIGHT, 8)
        btns.Add(bReject, 0)
        sizer.Add(btns, 0, wx.ALL | wx.ALIGN_RIGHT, 12)
        dlg.SetSizerAndFit(sizer)
        bAccept.Bind(wx.EVT_BUTTON, self._OnFancyDiscrepancyAccept)
        bReject.Bind(wx.EVT_BUTTON, self._OnFancyDiscrepancyReject)
        dlg.Bind(wx.EVT_CLOSE, self._OnFancyDiscrepancyReject)   # closing (X) counts as Reject -- the safe default
        self._fancyDiscrepancies=discrepancies
        self._fancyDiscDialog=dlg
        dlg.Show()

    #------------------
    def _OnFancyDiscrepancyAccept(self, event) -> None:
        for con, c, cur, fan, fc in getattr(self, "_fancyDiscrepancies", None) or []:
            if c == 2 and fc.Dates is not None and not fc.Dates.IsEmpty():
                nd=FanzineDateRange(); nd.Copy(fc.Dates); con.Dates=nd
            elif c == 3:
                con.Locale=(fc.Locale or "").strip()
            elif c == 4:
                con.GoHs=(fc.GoHs or "").strip()
        self._CloseFancyDiscrepancyDialog()
        self.RefreshWindow()

    #------------------
    def _OnFancyDiscrepancyReject(self, event) -> None:
        self._CloseFancyDiscrepancyDialog()

    #------------------
    def _CloseFancyDiscrepancyDialog(self) -> None:
        self._fancyDiscrepancies=None
        dlg=getattr(self, "_fancyDiscDialog", None)
        if dlg is not None:
            self._fancyDiscDialog=None
            dlg.Destroy()


    #------------------
    def RefreshWindow(self, StartRow: int=-1, EndRow: int=-1, StartCol: int=-1, EndCol: int=-1) -> None:
        # Log(f"RefreshWindow: Called: Refreshing {self.Seriesname}")
        self._grid.RefreshWxGridFromDatasource(StartRow=StartRow, EndRow=EndRow, StartCol=StartCol, EndCol=EndCol)
        # Log(f"RefreshWindow: RefreshWxGridFromDatasource() finished")
        self.UpdateNeedsSavingFlag()
        self.bUploadConSeries.Enabled=len(self.Seriesname) > 0
        self.bFillFromFancy.Enabled=self.Datasource.NumRows > 0         # the merge fills existing rows, so it needs some
        if getattr(self, "_fillRollback", None) is not None:
            # A modeless Fill-from-Fancy confirmation is pending: keep mutating actions disabled until it resolves.
            self.bFillFromFancy.Enabled=False
            self.bUploadConSeries.Enabled=False
        # Log(f"RefreshWindow: Done")

    #------------------
    def OnPopupCreateNewConPage(self, event):     

        name=""
        while True:
            name=MessageBoxInput("Enter name of convention instance to be added.", title="Create a New Convention Instance", initialValue=name, Parent=self)
            if name == "":
                return

            # Is this instance name already present?
            iexisting=next((i for i, row in enumerate(self.Datasource.Rows) if row.Name == name), None)
            if iexisting is None:
                break

            # It is. If its row has no page yet, offer to create that one (as a double-click on it would);
            # otherwise the only choices are a different name or cancel.
            if self.Datasource.Rows[iexisting].URL == "":
                dlg=wx.MessageDialog(self, f"Convention instance '{name}' is already listed in this convention series, but has no page yet.",
                                     "Convention Instance Already Listed", wx.YES_NO|wx.CANCEL|wx.ICON_QUESTION)
                dlg.SetYesNoCancelLabels(f"Create '{name}'", "Change the name", "Cancel")
            else:
                dlg=wx.MessageDialog(self, f"Convention instance '{name}' already exists in this convention series.",
                                     "Convention Instance Already Exists", wx.OK|wx.CANCEL|wx.ICON_QUESTION)
                dlg.SetOKCancelLabels("Change the name", "Cancel")
            resp=dlg.ShowModal()
            dlg.Destroy()
            if resp == wx.ID_YES:
                if self._BlockIfCrossLink(iexisting):
                    return
                self.EditConInstancePage(iexisting, Create=True)
                self.RefreshWindow()
                return
            if resp not in (wx.ID_NO, wx.ID_OK):
                return      # Cancel (or the dialog was closed)
            # "Change the name": loop and ask again, pre-filled with what was typed

        # Add a new, empty row. Clamp to the end of the real data: a click on a blank padding row past the
        # data would leave irow beyond the list, and InsertEmptyRows clamps the insert to the end -- so the
        # later Rows[irow] accesses would be out of range (IndexError). The new row goes at the list end.
        irow=min(self._grid.clickedRow, self.Datasource.NumRows)
        self._grid.Datasource.InsertEmptyRows(irow, 1)

        # Try to find this convention on Fancyclopedia to pre-fill its data.
        # This is a best-effort lookup — if the series isn't on Fancyclopedia, skip silently.
        _, cons=FetchConSeriesFromFancy(self.Seriesname, retry=True, silent=True)

        if cons is not None:
            for con in cons:
                if con.Name == name:
                    self.Datasource.Rows[irow]=con
                    self.EditConInstancePage(irow, Create=True)     # regenerates the neighbours itself if the page is created
                    self._grid.RefreshWxGridFromDatasource()
                    return

        # Not found on Fancyclopedia (or series has no Fancyclopedia page).
        # Ask the user whether to proceed with a blank entry or cancel.
        resp=wx.MessageBox(
            f"'{name}' was not found on Fancyclopedia 3.\nDo you want to create it anyway?",
            "Not found on Fancyclopedia", wx.YES_NO|wx.ICON_QUESTION)
        if resp != wx.YES:
            # Remove the empty row that was inserted and bail out.
            self._grid.DeleteRows(irow, 1)
            self.RefreshWindow()
            return

        # Pre-fill the row with the name the user already entered so the dialog
        # opens with it populated and the server directory is named correctly.
        self.Datasource.Rows[irow].Name=name

        self.EditConInstancePage(irow, Create=True)     # regenerates the neighbours itself if the page is created
        self._grid.RefreshWxGridFromDatasource()


    #------------------
    def OnPopupAllowEditCell(self, event):     
        # Append a (row, col) tuple for each cell allowing edit. This only lives for the life of this instance.
        icol=self._grid.clickedColumn
        irow=self._grid.clickedRow
        # Have we clicked on a selected block?
        if len(self._grid.Grid.SelectionBlockBottomRight) > 0 and len(self._grid.Grid.SelectionBlockTopLeft) > 0:
            cb=self._grid.Grid.SelectionBlockBottomRight[0].Col
            rb=self._grid.Grid.SelectionBlockBottomRight[0].Row
            ct=self._grid.Grid.SelectionBlockTopLeft[0].Col
            rt=self._grid.Grid.SelectionBlockTopLeft[0].Row
            if cb >= ct and rb >= rt and rb >= 0 and cb < self.Datasource.NumCols:
                for icol in range(ct, cb+1):
                    if self.Datasource.ColDefs[icol].IsEditable == IsEditable.Maybe:
                        for irow in range(rt, rb+1):
                            self._grid.AllowCellEdit(irow, icol)
        # RMBed on a single cell?
        elif icol < len(self.Datasource.ColDefs) and self.Datasource.ColDefs[icol].IsEditable == IsEditable.Maybe:
            self._grid.AllowCellEdit(irow, icol)
        self.RefreshWindow()

    # ------------------
    def OnPopupUnlink(self, event):
        irow=self._grid.clickedRow
        self.Datasource.Rows[irow].URL=""
        # The con is no longer in the running order, so its two former neighbours must point at each other (irow is
        # now skipped by GetPrevNext because its URL is empty). That happens when the series page is uploaded.
        self._navPending.update(n for n in self.GetPrevNext(irow) if n)
        self.RefreshWindow()
        self.UpdateNeedsSavingFlag()

    # ------------------
    def OnGridEditorShown(self, event):
        # A linked Display Name is locked -- it is renamed via the RMB menu, not edited in place.
        irow, icol=event.GetRow(), event.GetCol()
        if icol == 0 and irow < self.Datasource.NumRows and self.Datasource.Rows[irow].URL.strip() != "":
            event.Veto()
            return
        self._grid.OnGridEditorShown(event)

    # ------------------
    # Normalize a Special Link the way the old Link column did: strip a leading http(s):// and turn a
    # browser-pasted fanac.org/conpubs/... URL into the relative "../..." form.
    @staticmethod
    def _NormalizeSpecialLink(val: str) -> str:
        val=val.strip()
        m=re.match("^https?://(.*)$", val)
        if m is not None:
            val=str(m.group(1))
        m=re.match("^(www.)?fanac.org/conpubs/(.*)", val)
        if m is not None:
            val=f"../{m.groups()[1]}"
        return val

    # ------------------
    def OnPopupEditExtras(self, event):
        self.OnEditExtras(self._grid.clickedRow)

    # ------------------
    # Open the Extras dialog for a row and write the results back. The Special Link maps to the row's
    # URL: a value links the con via that link; clearing an existing special link leaves the row UNLINKED
    # (the default <Display Name>/index.html would point at a directory that does not exist); and a row
    # that was default-linked or unlinked with the field left blank is unchanged.
    def OnEditExtras(self, irow: int) -> None:
        if irow < 0 or irow >= self.Datasource.NumRows:
            return
        con=self.Datasource.Rows[irow]
        origURL=con.URL.strip()
        specialLink=origURL if origURL not in ("", "index.html") else ""
        with ExtrasDialog(self, specialLink, con.SpecialText, con.Notes) as dlg:
            if dlg.ShowModal() != wx.ID_OK:
                return
            newSL=self._NormalizeSpecialLink(dlg.SpecialLink)
            if newSL:
                con.URL=newSL                       # an explicit link (cross-link or custom path)
            elif origURL not in ("", "index.html"):
                con.URL=""                          # a special link was cleared -> unlinked placeholder
            # else: was default-linked or unlinked and the field stayed blank -> leave URL unchanged
            con.SpecialText=dlg.SpecialText
            con.Notes=dlg.Notes
        self.RefreshWindow()
        self.UpdateNeedsSavingFlag()

    #------------------
    # Give cross-link rows a distinct background so they're visually obvious. The grid calls this per
    # cell after its own coloring -- note the (icol, irow) argument order.
    def _TintCrossLinkRow(self, icol: int, irow: int) -> None:
        if irow >= self.Datasource.NumRows:
            return
        con=self.Datasource.Rows[irow]
        # Cross-link rows get only their Display Name (col 0) and Extras (col 1) cells tinted -- not the
        # whole row. (The grid resets every cell to white before calling this hook, so the other columns
        # stay white on their own.)
        if con.IsCrossLink and icol in (0, 1):
            self._grid.SetCellBackgroundColor(irow, icol, wx.Colour(224, 234, 255))
        # The Display Name shows in link-blue when linked, default black when not.
        if icol == 0:
            self._grid.Grid.SetCellTextColour(irow, icol, wx.Colour(0, 0, 238) if con.URL.strip() != "" else wx.BLACK)

    #------------------
    # Over the Display Name/Extras cell of a cross-link row, show a tooltip naming the convention series
    # and con instance the row links to. Any other cell shows no tooltip.
    def OnGridMotion(self, event):
        x, y=self.gRowGrid.CalcUnscrolledPosition(event.GetX(), event.GetY())
        row=self.gRowGrid.YToRow(y)
        col=self.gRowGrid.XToCol(x)
        tip=""
        if 0 <= row < self.Datasource.NumRows and col in (0, 1):
            tgt=self.Datasource.Rows[row].CrossLinkTarget()
            if tgt:
                owner, name=tgt
                tip=f"Linked to '{name}' in series '{owner}'"
        win=event.GetEventObject()
        if win.GetToolTipText() != tip:      # only update when the text changes, to avoid tooltip flicker
            win.SetToolTip(tip)
        event.Skip()

    #------------------
    # A cross-linked con is owned by another con series; its files can only be edited there. When the
    # row is a cross-link this explains where to edit it and returns True so callers can bail out.
    def _BlockIfCrossLink(self, irow: int) -> bool:
        if irow >= self.Datasource.NumRows:
            return False
        con=self.Datasource.Rows[irow]
        if not con.IsCrossLink:
            return False
        tgt=con.CrossLinkTarget()
        owner, name=tgt if tgt else ("another convention series", con.Name)
        wxMessageBox(f"'{con.Name}' is a cross-link: its publications are stored in the '{owner}' "
                     f"convention series as '{name}'.\n\n"
                     f"To edit them, open the '{owner}' series, open '{name}', and edit it there.",
                     "Cross-linked convention")
        return True

    #------------------
    def EditConInstancePage(self, irow: int, Create: bool=False) -> None:

        if self._BlockIfCrossLink(irow):
            return

        # We have three cases:
        # Case 1: edit a con that is on the list and that has an existing page. The URL is filled
        # Case 2: edit a con that is on the list but with no existing page. The URL is blank
        # Case 3: edit a blank line. No name, no URL

        if irow >= self.Datasource.NumRows:
            case=3
        else:
            row=self.Datasource.Rows[irow]
            if row.URL == "":
                case=2
            else:
                assert len(row.Name) > 0
                case=1

        # If the row has no page yet and one gets created here, its neighbours' prev/next buttons must be updated
        # to include it (see below).
        wasUnlinked=case != 1

        # We need the names of the previous and next con instance to edit or create the next and prev buttons.
        conname=self.Datasource[irow].Name if irow < self.Datasource.NumRows else ""   # case 3: a blank line past the data
        prevconname, nextconname=self.GetPrevNext(conname)
        with ModalDialogManager(ConInstanceDialogClass, self._basedirectoryFTP+"/"+self.Seriesname, self.Seriesname, conname, prevconname, nextconname, Create=Create) as dlg:

            if len(dlg.ReturnMessage) > 0:
                msg=dlg.ReturnMessage+"\n\nNothing was opened, so the page on the server is untouched. "
                if case == 1:
                    msg+="(If the page really is gone, Unlink this row and then double-click it to create a new one.)"
                else:
                    msg+="(This convention's folder already holds a page, but it could not be read. Try again; if it keeps failing, the page may be damaged.)"
                wx.MessageBox(msg)
                dlg.Destroy()
                return

            # Log("ModalDialogManager(ConInstanceDialogClass()) started")
            # Construct a description of the convention from the information in the con series entry, if any.
            if irow < self.Datasource.NumRows and len(dlg.ConInstanceTopText.strip()) == 0:
                row=self.Datasource.Rows[irow]
                dates=None
                if row.Dates is not None and type(row.Dates) is not str and not row.Dates.IsEmpty():
                    dates=str(row.Dates)
                locale=None
                if row.Locale is not None and len(row.Locale) > 0:
                    locale=row.Locale
                description=conname
                if dates is not None and locale is not None:
                    description+=" was held "+dates+" in "+locale+"."
                elif dates is not None:
                    description+=" was held "+dates+"."
                elif locale is not None:
                    description+=" was held in " +locale+"."
                if row.GoHs is not None and len(row.GoHs) > 0:
                    gohs=row.GoHs  # GoHs is plain text (html.unescape applied on download)
                    if ("," in gohs and not ", jr" in gohs) or "&" in gohs or " and " in gohs:
                        # Assume that the GoHs are comma-separated. We want to add an and (w/o a comma) between the last two
                        gohs=[x.strip() for x in gohs.split(",")]
                        gohs=", ".join(gohs[:-1])+" and "+gohs[-1]
                        description+="  The GoHs were "+gohs+"."
                    else:
                        description+="  The GoH was "+gohs+"."
                dlg.ConInstanceTopText=description

            dlg.ConInstanceName=conname
            dlg.ConInstanceFancyURL="fancyclopedia.org/"+WikiPagenameToWikiUrlname(conname)

            # Pass the con's date(s) (from its row on the series page) to the instance dialog for use in the PDF page header.
            if irow < self.Datasource.NumRows:
                rowDates=self.Datasource.Rows[irow].Dates
                if rowDates is not None and type(rowDates) is not str and not rowDates.IsEmpty():
                    dlg.ConInstanceDates=str(rowDates)

            # Give the instance dialog the OTHER created cons in this series (name + dates) as the targets for
            # its "Move to different con" item: those with a page (URL set) that aren't cross-links or this con.
            dlg.SiblingCons=[(rr.Name.strip(),
                              str(rr.Dates) if (rr.Dates is not None and type(rr.Dates) is not str and not rr.Dates.IsEmpty()) else "")
                             for rr in self.Datasource.Rows
                             if rr.Name.strip() and rr.Name.strip() != conname and rr.URL.strip() and not rr.IsCrossLink]

            dlg.MarkAsSaved()
            dlg.RefreshWindow()
            dlg.ShowModal() # We don't care about the return value because you can't cancel out of this dialog; all you can do is change nothing
            nextcon=getattr(dlg, "_moveToConNext", "")
            # Roll-up happens ONLY when the user explicitly uploaded the con's page (Upload button, or "upload"
            # on the Close prompt) -- never from merely opening and closing to browse. If it was uploaded and
            # every PDF in it is now stamped current, record that on this series page's roll-up marker for the
            # con and persist it to the CSP now. Raise-only: never lowers a marker.
            cipUploaded=dlg.Uploaded
            rollCip, rollPdf=dlg.RollupDoneVersions()

            # Only touch the row's Name/URL when the con's page was actually uploaded this session. Merely
            # opening the dialog to browse must not rename the row or point a page-less con (URL=="") at an
            # index.html that was never created.
            if cipUploaded:
                if self.Datasource.NumRows <= irow:
                    for i in range(irow-self.Datasource.NumRows+1):
                        self.Datasource.Rows.append(Con())
                self.Datasource.Rows[irow].Name=dlg.ConInstanceName.strip()
                self.Datasource.Rows[irow].URL="index.html"

        # Log("ModalDialogManager(ConInstanceDialogClass() done")

        # A page was just created for a previously unlinked con: it is now in the running order, so its neighbours'
        # prev/next buttons must point at it. (Only when it was actually uploaded -- otherwise there is no page
        # for them to point at.)
        if cipUploaded and wasUnlinked:
            self.RegenerateAdjacentConInstancePages(irow)

        if cipUploaded and rollCip and rollPdf:
            row=self.Datasource.Rows[irow]
            if row.DoneCipVersion < rollCip or row.DonePdfVersion < rollPdf:
                row.DoneCipVersion=rollCip
                row.DonePdfVersion=rollPdf
                self.UploadConSeries()

        # "Move to different con" closed this dialog asking us to open the target con for editing now.
        if nextcon:
            self.RefreshWindow()
            tgt=next((i for i, rr in enumerate(self.Datasource.Rows) if rr.Name.strip() == nextcon), None)
            if tgt is not None:
                self.EditConInstancePage(tgt)


    #------------------
    def OnPopupDeleteConPage(self, event):
        # Act on the selection only when the right-click lands inside it; otherwise on just the clicked row.
        clicked=self._grid.clickedRow
        if self._grid.HasSelection():
            top, _, bottom, _=self._grid.LocateSelection()
            if not (top <= clicked <= bottom):
                top=bottom=clicked
        else:
            top=bottom=clicked

        nrows=self.Datasource.NumRows
        if top < 0 or top >= nrows:
            return
        if bottom >= nrows:
            bottom=nrows-1

        names="\n    ".join(self.Datasource.Rows[i].Name for i in range(top, bottom+1))
        if bottom == top:
            intro=f"This will delete {names} "
            possessive="its directory"
        else:
            intro=f"This will delete the following {bottom-top+1} convention(s):\n    "+names+"\n"
            possessive="their directories"
        ret=wx.MessageBox(intro+"from the list of conventions on this page, but will not delete "+
                          possessive+" or files from fanac.org. You must use FTP to do that.", 'Warning', wx.OK|wx.CANCEL|wx.ICON_WARNING)
        if ret == wx.OK:
            # If a real (linked, non-cross-link) con is being removed, its former neighbours were pointing at
            # it, so they must be stitched together -- when the series page is uploaded. Capture them before the
            # rows go (prev of the block, next of the block); nothing to stitch when only unlinked/cross-link rows
            # are removed.
            realDeleted=any(self.Datasource.Rows[i].URL.strip() != "" and not self.Datasource.Rows[i].IsCrossLink
                            for i in range(top, bottom+1))
            prevcon, _=self.GetPrevNext(top)
            _, nextcon=self.GetPrevNext(bottom)
            self._grid.Grid.ClearSelection()
            self._grid.DeleteRows(top, bottom-top+1)
            self.RefreshWindow()
            if realDeleted:
                self._navPending.update(n for n in (prevcon, nextcon) if n)


    #------------------
    # This can only deal wityh a simple name: To popup menu item should not be enabled for cons with different links or extras
    def OnPopupRenameConInstancePage(self, event):
        irow=self._grid.clickedRow
        if self._BlockIfCrossLink(irow):    # renaming the server folder makes no sense for a cross-link
            return

        # We know from the RMB popup item activation rules that cols 0 and 1 are identical and this is a real row.
        newname=wxMessageDialogInput("Enter the new convention instance name.  Note that this will also rename the convention instance's folder on the server.", title="Renaming Convention Instance", initialValue=self.Datasource.Rows[irow].Name, parent=self)
        newname=newname.strip()
        if newname == "":
            return  # Bail out if no input provided

        Log(f"OnPopupRenameConInstancePage(row[{irow}] to '{newname}')")
        if self.Datasource.Rows[irow].URL == "":
            # An unlinked row has no page and so no server folder: just rename the row (saved with the series page).
            self.Datasource.Rows[irow].Name=newname
            self.RefreshWindow()
            return
        if not self.RenameConInstancePage(irow, newname):     # Updates the row name and regenerates the neighbours itself; leaves everything unchanged on failure
            return
        self._grid.RefreshWxGridFromDatasource()
        self.RefreshWindow()

        event.Skip()


    # Scan the series for the next and prev instance names
    def GetPrevNext(self, thisrow: str|int) -> tuple[str|None, str|None]:
        if isinstance(thisrow, str):
            # Find if thisrow is a string, find thisrow's index in the con series
            irow=-1
            for i, row in enumerate(self.Datasource.Rows):
                if row.Name == thisrow:
                    irow=i
                    break
            if irow == -1:
                return None, None
        else:
            irow=thisrow

        # Using that, find the previous and next names
        # A neighbour is a con instance that actually lives in THIS series: it must be linked (URL set) and
        # must not be a cross-link (a cross-link's page lives in another series, so a prev/next button built
        # for it here would point at a directory that does not exist).
        prev=nxt=""
        if irow > 0:
            for i in range(irow-1, -1, -1):
                if self.Datasource[i].URL != "" and not self.Datasource[i].IsCrossLink:
                    prev=self.Datasource.Rows[i].Name
                    break
        if irow+1 < self.Datasource.NumRows:
            for i in range(irow+1, self.Datasource.NumRows):
                if self.Datasource[i].URL != "" and not self.Datasource[i].IsCrossLink:
                    nxt=self.Datasource.Rows[i].Name
                    break

        return prev, nxt

    # ------------------
    # After a con is removed from the running order (unlinked, deleted, or moved/linked away), make its two
    # former neighbours point at each other across the gap. prev/nxt are con names ("" when there is none).
    def StitchConInstanceGap(self, prev: str, nxt: str, pm=None) -> None:
        if not prev and not nxt:
            return
        if pm is None:
            with ModalDialogManager(ProgressMessage2, "Regenerating adjacent con instance pages", parent=self) as pm:
                self.StitchConInstanceGap(prev, nxt, pm=pm)
            return
        if prev:
            self.DownloadThenUploadConInstancePage(self.Seriesname, prev, nextcon=nxt or "", pm=pm)
        if nxt:
            self.DownloadThenUploadConInstancePage(self.Seriesname, nxt, prevcon=prev or "", pm=pm)

    # ------------------
    # Regenerate the prev/next buttons of the cons queued in _navPending (see OnPopupUnlink, OnPopupDeleteConPage),
    # using the neighbours they have in the list as it stands now. A con that has since left the running order is
    # skipped; one whose regeneration fails stays queued for the next series upload.
    def _RegeneratePendingNav(self, pm) -> None:
        failed=set()
        for name in sorted(self._navPending):
            irow=next((i for i, r in enumerate(self.Datasource.Rows) if r.Name == name and r.URL != "" and not r.IsCrossLink), None)
            if irow is None:
                continue
            prev, nxt=self.GetPrevNext(irow)
            pm.Update(f"Updating navigation of '{name}'")
            if not self.DownloadThenUploadConInstancePage(self.Seriesname, name, prev, nxt, pm=pm):
                failed.add(name)
        self._navPending=failed




    def RenameConInstancePage(self, irow: int, newname: str) -> bool:

        oldname=self.Datasource.Rows[irow].Name

        with ModalDialogManager(ProgressMessage2, f"Renaming Con instance '{oldname}' as '{newname}' on server", parent=self) as pm:
            # Rename is relative to the FTP connection's current directory, so move to the series directory first.
            FTP().SetDirectory(f"{self._basedirectoryFTP}/{self.Seriesname}")
            if not FTP().Rename(oldname, newname):
                msg=FTP().LastMessage
                Log(f"RenameConInstancePage(): rename of '{oldname}' to '{newname}' failed. {msg}")
                wx.MessageBox(f"Could not rename '{oldname}' to '{newname}' on the server.  Nothing was changed.")
                return False

            # The rename succeeded, so update the row name before regenerating pages so they pick up the new name.
            self.Datasource.Rows[irow].Name=newname

            # Download and then Upload the Con instance page to update its new name.
            pm.Update(f"Refreshing '{newname}'")
            prev, nxt=self.GetPrevNext(irow)

            Log(f"RegenerateAdjacentConInstancePages '{prev}' and '{nxt}'")
            self.DownloadThenUploadConInstancePage(self.Seriesname, newname, prev, nxt, pm=pm)

            # Now do the same for the previous and next pages to update the inter-page links.
            self.RegenerateAdjacentConInstancePages(irow)

        return True

    #------------------
    # Take an existing con instance and move it to a new con series.  This can either be a simple move or a move-and-link
    # We allow convention xxx in series XXX to be moved to aseries YYY with new name yyy, and the entry in XXX being deleted or renamed with a link to the new location
    def OnPopupChangeConSeries(self, event):
        irowOld=self._grid.clickedRow
        if irowOld < 0 or irowOld >= self.Datasource.NumRows:
            Log("OnPopupChangeConSeries: bad irow="+str(irowOld))
            return
        if self._BlockIfCrossLink(irowOld):     # nothing local to move for a cross-link
            return

        ret=wxMessageBox("Is this a Move-(Maybe-Rename)-and-Link-Back? (No selects a simple Move.)", style=wx.YES_NO)
        IsMoveAndLink = ret == wx.ID_YES

        # Create a popup list dialog to select target con series.  Remove self to prevent user error
        # Do not allow selection of same series
        conseriesOld=self.Seriesname
        conserieslist=[x for x in self._conserieslist if x != conseriesOld]
        conseriesNew=""
        with wx.SingleChoiceDialog(None, "Pick a convention series to move it to", "Move a Convention", conserieslist) as dialog:
            if wx.ID_OK == dialog.ShowModal():
                conseriesNew=dialog.GetStringSelection()

        # Abort the operation if nothing is selected
        if conseriesNew == "":
            return

        connameOld=self.Datasource.Rows[irowOld].Name
        connameNew=connameOld
        connameNewOld=connameOld
        if IsMoveAndLink:
            # Ask for the new name of the convention instance
            connameNew=connameOld
            ret=MessageBoxInput("Name for Con Instance in new series", "New name for con instance", connameOld)
            if ret != "":
                connameNew=ret.strip()

            # Should a renamed link remain in the old convention series?  If no, newoldconname is ""
            # In the rare case that the old name is retained unchanged, it must still be entered
            ret=MessageBoxInput("Should a link remain in the old convention series?  If no, return the empty line", "Rename old con instance", connameOld)
            connameNewOld=ret.strip()

        # Ask for confirmation
        query=f"Move convention instance '{connameOld}' to new convention series '{conseriesNew}'"

        if IsMoveAndLink:
            if connameOld != connameNew:
                query+=f"   Rename as '{connameNew}' in new con series"
            if connameNewOld != connameOld:
                if connameNewOld != "":
                    query+=f"   and retain a link to it here as '{connameNewOld}'"
                else:
                    query+=f"   and remove it from '{conseriesOld}'"

        ret=wx.MessageBox(query, 'Warning', wx.OK|wx.CANCEL|wx.ICON_WARNING)
        if ret != wx.OK:
            return

        # We have enough information to do the move and have determined that it is safe to do.

        # A convention with sub-pages can't be moved by the simple file-by-file copy below: the copy would
        # fail on the sub-page *directories* and DeleteDir is not recursive, so the move would leave a
        # half-copied mess. Refuse here; such a con must be moved by hand.
        ciOld=ConInstance(f"{self._basedirectoryFTP}/{conseriesOld}", conseriesOld, connameOld)
        if ciOld.Download() and any(r.IsSubPageRow for r in ciOld.ConInstanceRows):
            wx.MessageBox(f"'{connameOld}' has sub-pages. Moving a convention that has sub-pages to another "
                          f"convention series is not supported here -- please move it by hand.",
                          'Cannot move', wx.OK|wx.ICON_WARNING)
            return

        # The real (unpacked) name of the con in the new series. Use it consistently for the new row, the
        # new directory, and the cross-link URL, so those can never drift apart.
        newName, _, newExtra=ConSeriesFrame.ConNameInfoUnpack(connameNew)

        # Load the target con series (hidden). Destroyed in the finally so the frame never leaks.
        newConSeriesFrame=ConSeriesFrame(self._basedirectoryFTP, conseriesNew, conserieslist, show=False)
        try:
            newSeriesInstanceNames=[x.Name for x in newConSeriesFrame.Datasource.Rows]

            # Find a location in the new con series where the con instance will be placed.  Assume the new con series is in alphabetic order by con instance name
            irowNew=len(newSeriesInstanceNames)
            if len(newSeriesInstanceNames) == 0:
                irowNew=0
            elif newName < newSeriesInstanceNames[0]:
                irowNew=0
            else:
                for i in range(1, len(newSeriesInstanceNames)):
                    if newName < newSeriesInstanceNames[i]:
                        irowNew=i
                        break

            # Insert an empty row there and copy the old con series row's data into it. Assign the already-parsed
            # field values straight across rather than going through the grid's [i]= setter, which re-parses the
            # date -- and crashes on a blank one (an empty or None date range). Only Dates/Locale/GoHs carry over;
            # Name/URL/Extra are set below. (Sharing the Dates object is safe: editing a date in the grid replaces
            # the whole object, it never mutates it in place.)
            # (Note that this is just copying the entry in the con series table, not the data it points to.)
            newConSeriesFrame.Datasource.InsertEmptyRows(irowNew, 1)
            src=self.Datasource.Rows[irowOld]
            dst=newConSeriesFrame.Datasource.Rows[irowNew]
            dst.Locale=src.Locale
            dst.GoHs=src.GoHs
            dst.Dates=src.Dates
            # The moved convention is a normal local entry in the new series (its files live there now), so
            # give the new row its new-series name and the standard local "index.html" link.
            dst.Name=newName
            dst.URL="index.html"
            dst.Extra=newExtra

            oldDirPath="/"+self.Seriesname+"/"+connameOld
            if self._basedirectoryFTP != "":
                oldDirPath=self._basedirectoryFTP+"/"+oldDirPath

            # The neighbours of the moving row in the OLD series, captured now -- before the row is removed or
            # turned into a cross-link -- so we can stitch the gap it leaves behind.
            oldPrev, oldNext=self.GetPrevNext(irowOld)

            #------------- Now do the copying and renaming --------------
            # Create the new con instance directory and copy the files into it.
            dirpathNew="/"+conseriesNew+"/"+newName
            if len(self._basedirectoryFTP) > 0:
                dirpathNew=self._basedirectoryFTP+"/"+dirpathNew

            with ModalDialogManager(ProgressMessage2, f"Creating {dirpathNew} and copying '{connameOld}' to it.", parent=self) as pm:
                UpdateFTPLog.LogText(f"Moving '{connameOld}' from '{oldDirPath}' to '{dirpathNew}' and renaming it '{newName}'")

                # The new con instance *directory* must not already exist.
                if FTP().PathExists(dirpathNew):
                    Log(f"OnPopupChangeConSeries: newDirPath '{dirpathNew}' already exists", isError=True)
                    wx.MessageBox(f"OnPopupChangeConSeries: newDirPath '{dirpathNew}' already exists. Move can not proceed.", 'Warning', wx.OK|wx.ICON_WARNING)
                    return

                FTP().MKD(dirpathNew)

                # Copy the contents of the old con instance directory to the new one. (Sub-pages were ruled
                # out above, so the listing is all files.)
                for file in FTP().Nlst(oldDirPath):
                    pm.Update(f"Copying {file}")
                    if not FTP().CopyFile(oldDirPath, dirpathNew, file):
                        msg=f"OnPopupChangeConSeries: Failure copying {file} from {oldDirPath} to {dirpathNew}\nThis will require hand cleanup."
                        Log(msg, isError=True)
                        wx.MessageBox(msg, 'Warning', wx.OK|wx.ICON_WARNING)
                        FTP().DeleteDir(dirpathNew)      # remove the half-copied new directory; the old series is untouched
                        return

                # Save the NEW series first, before touching the old one. If this fails, the old series has not
                # yet been changed (in memory or on the server), so nothing is left inconsistent.
                if not newConSeriesFrame.UploadConSeries():
                    wx.MessageBox(f"The files were copied, but the '{conseriesNew}' series page could not be saved. "
                                  f"The move was not completed.", 'Move failed', wx.OK|wx.ICON_WARNING)
                    return

                # The new series is safely up. Now update the OLD con series entry: a move-and-link that keeps a
                # link replaces the old row with a cross-link to the convention's new home; every other case
                # (simple move, or move-and-link with no link retained) removes the entry entirely.
                if IsMoveAndLink and connameNewOld != "":
                    # The retained entry becomes a cross-link to the new home. By convention the parenthesized
                    # part of Extra (SpecialText) is the convention's name on the far end of the cross-link,
                    # omitted when it would just duplicate the display name (cf. OnPopupLinkToAnotherConInstance).
                    row=self.Datasource.Rows[irowOld]
                    row.Name=connameNewOld
                    row.URL=f"../{quote(conseriesNew)}/{quote(newName)}/index.html"      # canonical, escaped cross-link to the new location
                    row.SpecialText="" if connameNewOld == newName else newName
                else:
                    del self.Datasource.Rows[irowOld]

                if not self.UploadConSeries():
                    wx.MessageBox(f"'{connameOld}' was copied into '{conseriesNew}', but the '{conseriesOld}' series page "
                                  f"could not be saved. Re-open '{conseriesOld}' and save it to finish the move.",
                                  'Partly done', wx.OK|wx.ICON_WARNING)
                    return

                # Both series pages are saved. The con's files now live only in the new series, so delete the
                # old directory (it is now orphaned in both the simple-move and the move-and-link cases).
                FTP().DeleteDir(oldDirPath)

                # Regenerate the prev/next navigation of the con pages the move disturbed.
                # New series: the moved page itself (its nav is stale from the old series) and its two new neighbours.
                pm.Update(f"Updating navigation in '{conseriesNew}'")
                nPrev, nNext=newConSeriesFrame.GetPrevNext(irowNew)
                newConSeriesFrame.DownloadThenUploadConInstancePage(conseriesNew, newName, nPrev, nNext, pm=pm)
                newConSeriesFrame.RegenerateAdjacentConInstancePages(irowNew, pm=pm)

                # Old series: the moved con is gone from the running order either way -- a simple move removes
                # the row, and a move-and-link leaves it as a cross-link (which is not a neighbour) -- so the
                # two former neighbours become adjacent and must be re-stitched.
                pm.Update(f"Updating navigation in '{conseriesOld}'")
                self.StitchConInstanceGap(oldPrev, oldNext, pm=pm)
        finally:
            newConSeriesFrame.Destroy()



    # ------------------
    # Guided tool to add a cross-link: pick the con series that owns the convention, pick the convention,
    # give it a display name here, and we build the canonical "../Owner/Con/index.html" link.
    def OnPopupLinkToAnotherConInstance(self, event):
        irow=self._grid.clickedRow

        # 1) Pick the con series that actually owns the convention.
        others=sorted(s for s in self._conserieslist if s and s != self.Seriesname)
        if not others:
            wxMessageBox("There are no other convention series to link to.")
            return
        with wx.SingleChoiceDialog(self, "Which convention series owns the convention you want to link to?",
                                   "Add cross-link -- owning series", others) as dlg:
            if dlg.ShowModal() != wx.ID_OK:
                return
            owner=dlg.GetStringSelection()

        # 2) Load that series (hidden) and list its real (non-cross-link) conventions.
        ownerFrame=ConSeriesFrame(self._basedirectoryFTP, owner, self._conserieslist, show=False)
        # Only conventions that actually have a page can be cross-link targets: a page-less row (empty URL)
        # or a cross-link would produce a link to a directory that does not exist.
        cons=[c for c in ownerFrame.Datasource.Rows if c.Name.strip() and c.URL.strip() and not c.IsCrossLink]
        ownerFrame.Destroy()
        if not cons:
            wxMessageBox(f"No conventions found in '{owner}'.")
            return
        with wx.SingleChoiceDialog(self, f"Which convention in '{owner}'?",
                                   "Add cross-link -- convention", [c.Name for c in cons]) as dlg:
            if dlg.ShowModal() != wx.ID_OK:
                return
            target=cons[dlg.GetSelection()]

        # 3) The name to show for it in this series. Default to whatever the user already typed on this
        #    row (its name in this series), or the owning-series name if the row is blank.
        row=self.Datasource.Rows[irow]
        defaultName=row.Name.strip() or target.Name
        yyy=MessageBoxInput(f"Name to show in '{self.Seriesname}' for this cross-link:",
                            "Add cross-link -- display name", initialValue=defaultName).strip()
        if not yyy:
            yyy=defaultName

        # 4) Fill the row: Display Name, the canonical "../Owner/Con/index.html" Special Link (URL), and the
        #    owning-series name as Special Text -- the "(alternate name)" -- unless that just duplicates the
        #    Display Name. Plus a display-only snapshot of Dates/Locale/GoHs (does not auto-track X).
        row.Name=yyy
        row.URL=f"../{quote(owner)}/{quote(target.Name)}/index.html"
        row.SpecialText="" if yyy == target.Name else target.Name
        row.Dates=target.Dates
        row.Locale=target.Locale
        row.GoHs=target.GoHs
        self.RefreshWindow()
        event.Skip()


    #------------------
    def OnTextFancyURL(self, event):      
        self.RefreshWindow()

    #------------------
    def OnTextConSeriesName( self, event ):     
        self.RefreshWindow()

    #-----------------
    # When the user edits the ConSeries name, we update the Fancy URL (but not vice-versa)
    def ConTextConSeriesKeyUp(self, event):     
        self.TextFancyURL="fancyclopedia.org/"+WikiPagenameToWikiUrlname(self.tConSeries.GetValue())

    #------------------
    def OnTextComments(self, event):      
        self.RefreshWindow()

    #------------------
    def OnGridCellRightClick(self, event):     
        self._grid.OnGridCellRightClick(event, self.m_GridPopup)  # Set enabled state of default items; set all others to False

        icol=self._grid.clickedColumn
        irow=self._grid.clickedRow

        if len(event.EventObject.SelectionBlockBottomRight) > 0 and len(event.EventObject.SelectionBlockTopLeft) > 0:
            cb=event.EventObject.SelectionBlockBottomRight[0].Col
            rb=event.EventObject.SelectionBlockBottomRight[0].Row
            ct=event.EventObject.SelectionBlockTopLeft[0].Col
            rt=event.EventObject.SelectionBlockTopLeft[0].Row
            if cb >= ct and rb >= rt and rb >= 0 and cb < self.Datasource.NumCols:
                self.m_popupAllowEditCell.Enabled=True
        elif icol < len(self.Datasource.ColDefs) and self.Datasource.ColDefs[icol].IsEditable == IsEditable.Maybe:
            self.m_popupAllowEditCell.Enabled=True

        if irow < self.Datasource.NumRows:
            self.m_popupDeleteConPage.Enabled=True      # Delete works from a click in any column

        if icol == 0:      # These popup options work on the 1st column only
            self.m_popupCreateNewConPage.Enabled=True
            if irow < self.Datasource.NumRows:
                if len(self.Datasource.Rows[irow].URL) > 0:   # Only if there's a link in the row
                    self.m_popupUnlink.Enabled=True

        # Adding a cross-link works from a click in any column, as long as the row's Display Name is unlinked.
        if irow < self.Datasource.NumRows and len(self.Datasource.Rows[irow].URL) == 0:
            self.m_popupLinkToOtherConventionInstance.Enabled=True

        if icol == 0 and irow < self.Datasource.NumRows:
            self.m_popupRenameConInstancePage.Enabled=True      # Renaming is offered on the Display Name column

        if icol == 1 and irow < self.Datasource.NumRows:
            self.m_popupEditExtras.Enabled=True                 # Edit Extras is offered on the Extras column

        if irow < self.Datasource.NumRows and self.Datasource.Rows[irow].URL is not None and self.Datasource.Rows[irow].URL != "":
            self.m_popupChangeConSeries.Enabled=True    # Enable only for rows that exist and point to a con instance

        # "Bring up to date" is offered for created con pages of THIS series (not unlinked rows, not cross-links
        # whose files live elsewhere). The whole-series variant is a series-wide action, always available.
        if irow < self.Datasource.NumRows and self.Datasource.Rows[irow].URL == "index.html":
            self.m_popupBringUpToDate.Enabled=True
        self.m_popupBringSeriesUpToDate.Enabled=True

        self.m_popupUpdateFromFancy.Enabled=True        # a series-wide action; always available

        self.PopupMenu(self.m_GridPopup)

    # ------------------
    def OnGridCellDoubleClick(self, event):     
        self._grid.OnGridCellDoubleClick(event)
        if self._grid.clickedRow >= self.Datasource.NumRows:
            return      # Double-clicking below the bottom means nothing

        # A double-click on the Extras cell opens the Extras dialog (item 7 / Q7).
        if self._grid.clickedColumn == self.Datasource.ColDefs.index("Extras"):
            self.OnEditExtras(event.GetRow())
            return

        # A double-click anywhere else on the row opens/creates the con instance.
        irow=event.GetRow()
        event.Skip(False)   # Don't also start the in-place cell editor once the page dialog closes
        if self._BlockIfCrossLink(irow):
            return
        url=self.Datasource[irow].URL

        # If we double-click on a line that is not yet linked, allow the user to create one.
        if url == "":
            if wx.ID_YES != wxMessageBox(f"No page exists for this convention. Do you wish to create one?", style=wx.YES_NO):
                event.Skip()    # Declined: let the double-click edit the cell in place, as it did before
                return
            # EditConInstancePage() will create a new con instance and populate it from the row.

        # Only an unlinked row may open as a new, empty page. A linked row has a page on the server: if it
        # can't be downloaded we must refuse, not open an empty editor whose upload would replace it.
        self.EditConInstancePage(irow, Create=(url == ""))

        self.RefreshWindow()


    #-------------------
    def OnKeyDown(self, event):
        self._grid.OnKeyDown(event)
        self.UpdateNeedsSavingFlag()

    #-------------------
    def OnKeyUp(self, event):     
        self._grid.OnKeyUp(event)

    #------------------
    def OnPopupCopy(self, event):      
        self._grid.OnPopupCopy(event)

    #------------------
    def OnPopupPaste(self, event):      
        self._grid.OnPopupPaste(event)
        self.UpdateNeedsSavingFlag()


    def OnGridCellChanged(self, event):                    

        # If we're editing the con instance name, we need to record this so that extra processing ca take place on save
        irow=event.GetRow()
        icol=event.GetCol()

        # Linked Display Names are locked (renamed via the RMB menu), so an in-cell edit only ever lands
        # on an unlinked placeholder name or on another editable column -- all handled the same way.
        # (The browser-URL -> "../" normalization that used to live here for the Link column moves to the
        # Extras dialog's Special Link field in the next stage.)
        val=self._grid.Grid.GetCellValue(irow, icol)
        self._grid.GridCellChangeProcessing(irow, icol, val)
        self.UpdateNeedsSavingFlag()




    # ------------------
    def OnRegenerateConPages(self, event):
        ret=wx.MessageBox("Are you sure you want to regenerate this convention series's ConInstance pages?", "Are you sure?", wx.OK | wx.CANCEL)
        if ret == wx.CANCEL:
            return

        Log(f"OnRegenerateConPages() called")
        self.RegenerateConPages()


    # ------------------
    # Regenerate (download, then upload again) each of this series' con instance pages, which rewrites it with
    # the current template, series name and prev/next buttons. Returns the names of the cons whose page could
    # not be regenerated.
    def RegenerateConPages(self) -> list[str]:
        failed: list[str]=[]
        with ModalDialogManager(ProgressMessage2, f"Regenerating all con pages in this con series", parent=self) as pm:
            for irow in range(self.Datasource.NumRows):
                if self.Datasource[irow].URL == "":
                    continue    # An unlinked con has no page to regenerate
                # Do nothing in cases with complex names (e.g., extras or differing links)
                if self.Datasource[irow].URL != "index.html":
                    Log(f"OnRegenerateConPages(): Skipping {self.Datasource[irow].Name} because of non-empty extra or URL, Name='{self.Datasource[irow].Name}'   Link='{self.Datasource[irow].URL}'  Extra='{self.Datasource[irow].Extra}'")
                    continue
                pm.Update(f"Regenerating all con pages in this con series: {self.Datasource[irow].Name}")
                prevname, nextname=self.GetPrevNext(self.Datasource[irow].Name)
                # We download the page, but don't actually open the dialog.  Then we upload the page which regenerates it.
                if not self.DownloadThenUploadConInstancePage(self.Seriesname, self.Datasource[irow].Name, prevcon=prevname, nextcon=nextname, pm=pm):
                    failed.append(self.Datasource[irow].Name)
        return failed


    # ------------------
    # Measure what RegenerateConPagesAndPdfHeaders would have to do, by reading each of this series' convention
    # pages and their sub-pages. Changes nothing. Returns a dict:
    #   cons, subpages, pdfs    how many convention pages, sub-pages and PDFs there are
    #   mb                      the PDFs' total size in MB (as listed on the pages)
    #   unreadable              the names of the pages that could not be read
    #   secondsPerPage          how long it took to read a page, on average -- a measure of the connection
    def SurveyForRegeneration(self) -> dict:
        survey={"cons": 0, "subpages": 0, "pdfs": 0, "mb": 0.0, "unreadable": [], "secondsPerPage": 0.0}
        seriesdir=f"{self._basedirectoryFTP}/{self.Seriesname}"
        nread=[0]
        start=time.monotonic()

        # Count a page's own PDFs, then descend into each of its sub-pages -- to any depth, the same way the
        # regeneration does -- so the estimate covers the whole tree.
        def Descend(page, pagedir: str) -> None:
            for r in page.ConInstanceRows:
                if r.IsSubPageRow and r.SiteFilename.strip():
                    nread[0]+=1
                    sp=ConInstance(pagedir, self.Seriesname, r.SiteFilename.strip())
                    if sp.Download():
                        survey["subpages"]+=1
                        Descend(sp, f"{pagedir}/{r.SiteFilename.strip()}")
                    else:
                        survey["unreadable"].append(f"{pagedir}/{r.SiteFilename.strip()}".lstrip("/"))
                elif not r.IsTextRow and not r.IsLinkRow and not r.IsSubPageRow and ExtensionMatches(r.SiteFilename, ".pdf"):
                    survey["pdfs"]+=1
                    survey["mb"]+=r.Size

        with ModalDialogManager(ProgressMessage2, f"Checking how much there is in '{self.Seriesname}'", parent=self) as pm:
            for con in self.Datasource.Rows:
                if con.URL != "index.html":
                    continue    # Unlinked, or a cross-link into another series
                pm.Update(f"Checking {con.Name}")
                nread[0]+=1
                ci=ConInstance(seriesdir, self.Seriesname, con.Name)
                if not ci.Download():
                    survey["unreadable"].append(con.Name)
                    continue
                survey["cons"]+=1
                Descend(ci, f"{seriesdir}/{con.Name}")
        if nread[0] > 0:
            survey["secondsPerPage"]=(time.monotonic()-start)/nread[0]
        return survey


    # ------------------
    # Regenerate everything in this series that carries its location. For each convention: re-stamp the headers
    # of its PDFs and of its sub-pages' PDFs (they link to the convention's page), and upload its page and its
    # sub-pages again. This is far more work than RegenerateConPages, which only uploads the convention pages
    # again: every PDF is downloaded and uploaded. Returns a list of what could not be done (empty if all OK).
    def RegenerateConPagesAndPdfHeaders(self) -> list[str]:
        # A rename relocates: every PDF header must be rewritten regardless of its version (onlyStale=False),
        # and every con must be visited (skipCurrent=False).
        return self._WalkSeriesPdfs(onlyStale=False, skipCurrent=False, title=f"Updating the conventions in '{self.Seriesname}'")


    # ------------------
    # Bring this series up to date: visit each con instance, but skip one whose roll-up marker already shows it
    # at the current CIP and PDF versions (no download), and for the rest re-stamp only the PDFs that are behind
    # (onlyStale=True) and regenerate the page. Records progress in the con-series page's markers as it goes, so
    # a later run resumes cheaply. Returns a list of what could not be done (empty if all OK).
    def BringSeriesUpToDate(self, ctl=None) -> list[str]:
        return self._WalkSeriesPdfs(onlyStale=True, skipCurrent=True, title=f"Bringing '{self.Seriesname}' up to date", ctl=ctl)


    # ------------------
    # RMB "Bring up to date": bring the selected convention(s) fully up to date. RMB "Bring whole series up to date"
    # does the same for every created convention in the series. Re-stamp any out-of-date PDF headers (theirs and
    # their sub-pages'), regenerate the pages, record the roll-up markers, then upload this series page. A convention
    # already current is skipped (its marker is trusted), so re-running is cheap. This is the explicit, from-the-CSP
    # way to advance the markers; ordinary editing never does unattended cascades.
    def OnPopupBringConUpToDate(self, event):
        # The selected con rows (a block, or the single right-clicked row); keep only created con pages of THIS series.
        if self._grid.HasSelection():
            top, _, bottom, _=self._grid.LocateSelection()
        else:
            top=bottom=self._grid.clickedRow
        if top < 0:
            return
        if bottom >= self.Datasource.NumRows:
            bottom=self.Datasource.NumRows-1
        targets=[i for i in range(top, bottom+1) if self.Datasource.Rows[i].URL == "index.html"]
        if not targets:
            wx.MessageBox("Select one or more created conventions of this series.\n\nUnlinked rows and cross-links "
                          "into other series cannot be brought up to date here.", "Bring up to date", wx.OK|wx.ICON_WARNING)
            return
        self._BringConsUpToDate(targets, "the selected convention(s)")


    def OnPopupBringSeriesUpToDate(self, event):
        targets=[i for i, r in enumerate(self.Datasource.Rows) if r.URL == "index.html"]
        if not targets:
            wx.MessageBox(f"'{self.Seriesname}' has no created conventions to bring up to date.", "Bring up to date", wx.OK|wx.ICON_WARNING)
            return
        self._BringConsUpToDate(targets, f"the whole '{self.Seriesname}' series")


    # Shared core for the two "Bring up to date" items: confirm (with a do-not-interrupt warning), bring the given
    # created-con rows up to date (only out-of-date work is done; already-current cons are skipped), report.
    def _BringConsUpToDate(self, targets: list[int], scopeLabel: str) -> None:
        header=f"Bring up to date {scopeLabel}"
        if len(targets) <= 12:
            names="\n    ".join(self.Datasource.Rows[i].Name for i in targets)
            intro=f"{header}?\n\n    {names}\n\n"
        else:
            intro=f"{header} ({len(targets)} conventions)?\n\n"
        msg=(intro +
             "Any out-of-date PDF headers (theirs and their sub-pages') will be re-stamped, the pages regenerated, "
             "and this series page updated. A convention that is already current is left untouched.\n\n"
             "Once it has started it must run to the end. Until ConEditor says it has finished, do NOT close "
             "ConEditor, let the computer sleep, or disconnect from the network.")
        if wx.MessageBox(msg, "Bring up to date", wx.OK|wx.CANCEL|wx.CANCEL_DEFAULT|wx.ICON_WARNING) != wx.OK:
            return

        # Run it against a live progress dialog (log + remaining counts + Pause/Resume/Quit). The rest of the app
        # is disabled while it runs; the walk pumps events at each PDF so the buttons stay responsive.
        title=f"Bringing {len(targets)} convention(s) in '{self.Seriesname}' up to date"
        ctl=BringUpToDateProgress(self, f"Bring up to date — {self.Seriesname}", showSeries=False)
        disabler=wx.WindowDisabler(ctl)
        ctl.Show()
        problems=[]
        errmsg=None
        try:
            problems=self._WalkSeriesPdfs(onlyStale=True, skipCurrent=True, title=title, rowIndices=targets, ctl=ctl)
        except Exception as e:
            LogError(f"Bring up to date ('{self.Seriesname}') stopped on an unexpected error: {e}")
            errmsg=str(e)
        finally:
            del disabler
            quit=ctl.QuitRequested
            ctl.Destroy()
        self.RefreshWindow()

        if errmsg is not None:
            wx.MessageBox(f"Bringing '{self.Seriesname}' up to date stopped on an unexpected error:\n\n{errmsg}\n\n"
                          "The work finished before the error has been saved to the server, so running Bring up to "
                          "date again will resume from where it stopped (it won't redo the PDFs already done).",
                          "Bring up to date", wx.OK|wx.ICON_ERROR)
        elif quit:
            wx.MessageBox("Stopped at your request. The work finished before you quit has been saved.",
                          "Bring up to date", wx.OK|wx.ICON_INFORMATION)
        elif problems:
            for p in problems:
                Log(f"Bring up to date: {p}", isError=True)
            wx.MessageBox("Finished, but some things could not be updated:\n\n    "+"\n    ".join(problems),
                          "Bring up to date", wx.OK|wx.ICON_ERROR)
        else:
            wx.MessageBox(f"Finished. {len(targets)} convention(s) are up to date.", "Bring up to date", wx.OK|wx.ICON_INFORMATION)


    # ------------------
    # The (CSP-format, CIP-format, PDF-header) versions this whole series can be certified complete at right now,
    # for the roll-up marker the main con list keeps for it. Certified only when the series page was just written
    # by current code (so its CSP format is current, which the caller guarantees by calling this right after an
    # upload) AND every linked con instance already carries a current roll-up marker. Unlinked cons and cross-links
    # (whose files live in another series) don't count. Returns (0, 0, 0) when it can't be certified; the caller
    # uses this only to RAISE a marker, never to lower one.
    def SeriesRollupDoneVersions(self) -> tuple[int, int, int]:
        linked=[r for r in self.Datasource.Rows if r.URL == "index.html"]   # real con pages, not unlinked, not cross-links
        if not all(r.DoneCipVersion >= CIP_FORMAT_VERSION and r.DonePdfVersion >= PDF_HEADER_VERSION for r in linked):
            return (0, 0, 0)
        return (CSP_FORMAT_VERSION, CIP_FORMAT_VERSION, PDF_HEADER_VERSION)


    # ------------------
    # Shared loop behind the two above. For each linked con: optionally skip it if its marker is already current;
    # otherwise open it (window never shown), re-stamp its PDFs (all, or only stale ones), regenerate its page
    # and sub-pages, and -- if that all succeeded -- stamp the con's roll-up marker to the current versions. The
    # con-series page is uploaded at the end so the markers (and, for a rename, the new name) are saved.
    def _WalkSeriesPdfs(self, onlyStale: bool, skipCurrent: bool, title: str, rowIndices: list[int]|None=None, ctl=None) -> list[str]:
        try:
            import fitz as _fitz_check  # noqa: F401
        except ImportError:
            # Without PyMuPDF the PDFs can't be re-stamped, so do only what can be done: the convention pages.
            # (No markers are set -- the PDFs are not known to be current.)
            problems=[f"The page of {name} could not be updated" for name in self.RegenerateConPages()]
            return ["PyMuPDF is not installed, so the headers inside the PDFs, and the sub-pages, were not updated"]+problems

        # The created con pages of this series we will walk, in order (optionally restricted to a chosen subset).
        targetCons=[i for i, con in enumerate(self.Datasource.Rows)
                    if con.URL == "index.html" and (rowIndices is None or i in rowIndices)]

        # The body of the loop, run either into a bring-up-to-date progress dialog (ctl) or a plain ProgressMessage2.
        def run(pm) -> list[str]:
            problems: list[str]=[]
            done=0
            if ctl is not None:
                ctl.SetConsRemaining(len(targetCons))
            try:
                for irow in targetCons:
                    con=self.Datasource.Rows[irow]
                    if skipCurrent and con.DoneCipVersion >= CIP_FORMAT_VERSION and con.DonePdfVersion >= PDF_HEADER_VERSION:
                        done+=1
                        if ctl is not None:
                            ctl.SetConsRemaining(len(targetCons)-done)
                        continue    # already current -- don't even download it
                    pm.Update(f"Updating {con.Name}")
                    prevname, nextname=self.GetPrevNext(irow)
                    # The con instance window (never shown) does the work: it knows how to build a PDF's header.
                    dlg=ConInstanceDialogClass(f"{self._basedirectoryFTP}/{self.Seriesname}", self.Seriesname, con.Name, prevname, nextname, Create=False, pm=pm)
                    dlg._bringCtl=ctl           # let the con dialog log PDFs, update counts, and honor Pause/Quit
                    try:
                        if len(dlg.ReturnMessage) > 0:
                            problems.append(f"The page of {con.Name} could not be read, so it and its PDFs were not updated")
                            continue
                        dlg.ConInstanceName=con.Name
                        if con.Dates is not None and type(con.Dates) is not str and not con.Dates.IsEmpty():
                            dlg.ConInstanceDates=str(con.Dates)
                        conProblems=dlg.RegeneratePageAndPdfHeaders(pm, onlyStale=onlyStale)
                    finally:
                        dlg.Destroy()
                    problems.extend(conProblems)
                    quit=ctl is not None and ctl.QuitRequested
                    if not conProblems and not quit:
                        # The con is now fully current: record it so a later run skips it without a download.
                        con.DoneCipVersion=CIP_FORMAT_VERSION
                        con.DonePdfVersion=PDF_HEADER_VERSION
                    done+=1
                    if ctl is not None:
                        ctl.SetConsRemaining(len(targetCons)-done)
                    if quit:
                        break       # user quit; stop taking on new cons (what is done is saved below)
            finally:
                # Always save the series page -- even if a con threw partway -- so the markers for the cons that DID
                # finish are recorded and a later run resumes cheaply (each finished con's PDFs are already saved on
                # its own page). The original error, if any, still propagates out of this finally to the caller.
                pm.Update(f"Saving /{self.Seriesname}/index.html")
                if not self.UploadConSeries():
                    problems.append(f"The '{self.Seriesname}' series page could not be uploaded, so its progress was not saved.")
                elif ctl is not None:
                    ctl.LogItem(f"Saved CSP {self.Seriesname}")
            return problems

        if ctl is not None:
            return run(ctl)     # the progress dialog is the "pm" too (it duck-types ProgressMessage2.Update)
        with ModalDialogManager(ProgressMessage2, title, parent=self) as pm:
            return run(pm)


    # ------------------
    # When a page gets added, deleted, or renamed, the adjacent pages need to be regenerated to update the next/prev buttons
    def RegenerateAdjacentConInstancePages(self, irow: int, pm=None):

        prev, nxt=self.GetPrevNext(irow)
        irow_name=self.Datasource[irow].Name

        Log(f"RegenerateAdjacentConInstancePages '{prev}' and '{nxt}'")

        if pm is None:
            with ModalDialogManager(ProgressMessage2, "Regenerating adjacent con instance pages", parent=self) as pm:
                if prev:
                    self.DownloadThenUploadConInstancePage(self.Seriesname, prev, nextcon=irow_name, pm=pm)
                if nxt:
                    self.DownloadThenUploadConInstancePage(self.Seriesname, nxt, prevcon=irow_name, pm=pm)
                return

        if prev:
            self.DownloadThenUploadConInstancePage(self.Seriesname, prev, nextcon=irow_name, pm=pm)
        if nxt:
            self.DownloadThenUploadConInstancePage(self.Seriesname, nxt, prevcon=irow_name, pm=pm)




    # ------------------
    # Download a con instance and then immediately re-upload it.  This will regenerate the page using the latest template and processing.
    # It will also update the next/prev buttons at the bottom.
    def DownloadThenUploadConInstancePage(self, seriesname: str, conname: str, prevcon: str|None=None, nextcon: str|None=None, pm=None) -> bool:

        # Download a con instance page
        ci=ConInstance(f"{self._basedirectoryFTP}/{seriesname}", seriesname, conname)
        if not ci.Download():
            LogError(f"DownloadThenUploadConInstancePage(): Download of '{conname}' failed.")
            return False

        # Override the nav values read from the server only when the caller supplies them.
        # Passing None leaves the downloaded value intact.
        if prevcon is not None:
            ci.PrevConInstanceName=prevcon
        if nextcon is not None:
            ci.NextConInstanceName=nextcon

        if not ci.Upload(conname):
            LogError(f"DownloadThenUploadConInstancePage(): Upload of '{conname}' failed.")
            return False

        return True


    # ------------------
    def OnClose(self, event):                             
        self.SetReturnCode(wx.OK)

        if self._fancydownloadfailed:
            self.SetReturnCode(wx.CANCEL)   # We tried a download from Fancy and it failed.
        choice=OnCloseHandling3(event, self.NeedsSaving(), "The convention series has been changed but not yet uploaded.")
        if choice == "cancel":
            return
        if choice == "upload":
            if not self.UploadConSeries():
                return                      # upload failed -- keep the window open so the changes aren't lost
            self.EndModal(wx.OK)
            return

        # If anything was uploaded to the website, then we return OK indicating something happened
        if self._uploaded:
            self.EndModal(wx.OK)
            return

        # Otherwise, we return Cancel
        self.EndModal(wx.CANCEL)


    def OnSetShowEmptyRadioBox(self, event):     
        Settings().Put("ConSeriesFramePage:Show empty", self.m_radioBoxShowEmpty.GetSelection())
