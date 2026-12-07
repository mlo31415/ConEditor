from __future__ import annotations

import re
import urllib.request
from urllib.parse import urlsplit, urlunsplit

import wx
import wx.html2

from Log import LogError
from WxHelpers import ModalDialogManager, ProgressMessage2


# Pick one page of a PDF on the web: the user browses (an embedded Edge browser) to the PDF they want; following a
# link to a PDF opens it here instead, page by page, and "Use this page" returns the PDF's URL with "#page=N" -- the
# standard fragment that makes a browser open the PDF at that page.

DEFAULT_START_URL="https://fanac.org/fanzines/Classic_Fanzines.html"     # used when the settings file names none


# Is this the URL of a PDF?  (Judged by the path, so a query or "#page=N" doesn't hide it.)
def IsPdfURL(url: str) -> bool:
    return urlsplit(url.strip()).path.lower().endswith(".pdf")

# The URL without its "#..." fragment.
def StripFragment(url: str) -> str:
    return urlunsplit(urlsplit(url.strip())._replace(fragment=""))

# The 1-based page named by a "#page=N" (possibly among other "&"-separated parameters), or 1.
def PageFromURL(url: str) -> int:
    m=re.search(r"(?:^|&)page=(\d+)", urlsplit(url.strip()).fragment)
    return max(1, int(m.group(1))) if m else 1

# The link to page N (1-based) of the PDF at url.
def PageURL(url: str, page: int) -> str:
    return f"{StripFragment(url)}#page={page}"


# Download a PDF's bytes over HTTP, reporting progress (in MB) through pm. Raises on failure.
def DownloadPdf(url: str, pm=None) -> bytes:
    req=urllib.request.Request(StripFragment(url), headers={"User-Agent": "Mozilla/5.0"})
    chunks=[]
    total=0
    with urllib.request.urlopen(req, timeout=60) as resp:
        while True:
            chunk=resp.read(1024*1024)
            if not chunk:
                break
            chunks.append(chunk)
            total+=len(chunk)
            if pm is not None:
                pm.Update(f"Downloading: {total/(1024**2):.1f} MB")
    return b"".join(chunks)


class PdfPagePickerDialog(wx.Dialog):
    def __init__(self, parent, startURL: str) -> None:
        wx.Dialog.__init__(self, parent, title="Link to a PDF page", size=(1100, 900),
                           style=wx.DEFAULT_DIALOG_STYLE|wx.RESIZE_BORDER|wx.MAXIMIZE_BOX)
        self.Result: str=""         # the chosen "...pdf#page=N", set when the user clicks "Use this page"
        self._doc=None              # the open PDF (a fitz Document), or None while browsing
        self._pdfURL: str=""        # its URL, without any fragment
        self._page: int=0           # the 0-based page shown

        # Top line: <Back> [address]
        self.bBack=wx.Button(self, label="< Back")
        self.bBack.SetToolTip("Back to the previous web page (or, from a PDF, back to the web page that linked to it)")
        self.bBack.Bind(wx.EVT_BUTTON, self.OnBack)
        self.tAddress=wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
        self.tAddress.SetToolTip("Type or paste an address and press Enter")
        self.tAddress.Bind(wx.EVT_TEXT_ENTER, self.OnAddressEnter)
        top=wx.BoxSizer(wx.HORIZONTAL)
        top.Add(self.bBack, 0, wx.ALIGN_CENTER_VERTICAL|wx.RIGHT, 6)
        top.Add(self.tAddress, 1, wx.ALIGN_CENTER_VERTICAL)

        # The middle: the browser, or the PDF viewer
        self._book=wx.Simplebook(self)
        self._web=self._MakeBrowser(self._book)
        self._book.AddPage(self._web, "web")
        self._book.AddPage(self._MakePdfViewer(self._book), "pdf")

        # Bottom line: the chosen page and the buttons
        self.tStatus=wx.StaticText(self, label="Browse to a PDF and click its link to open it here.")
        self.bUse=wx.Button(self, wx.ID_OK, label="Use this page")
        self.bUse.Bind(wx.EVT_BUTTON, self.OnUseThisPage)
        self.bUse.Enable(False)
        bCancel=wx.Button(self, wx.ID_CANCEL)
        bottom=wx.BoxSizer(wx.HORIZONTAL)
        bottom.Add(self.tStatus, 1, wx.ALIGN_CENTER_VERTICAL|wx.RIGHT, 12)
        bottom.Add(self.bUse, 0, wx.RIGHT, 6)
        bottom.Add(bCancel, 0)

        sizer=wx.BoxSizer(wx.VERTICAL)
        sizer.Add(top, 0, wx.EXPAND|wx.ALL, 6)
        sizer.Add(self._book, 1, wx.EXPAND|wx.LEFT|wx.RIGHT, 6)
        sizer.Add(bottom, 0, wx.EXPAND|wx.ALL, 6)
        self.SetSizer(sizer)
        self.Bind(wx.EVT_CHAR_HOOK, self.OnCharHook)
        self.CentreOnParent()

        self.Go(startURL)


    # ---------------- the browser ----------------
    def _MakeBrowser(self, parent) -> wx.Window:
        backend=wx.html2.WebViewBackendEdge if wx.html2.WebView.IsBackendAvailable(wx.html2.WebViewBackendEdge) else wx.html2.WebViewBackendDefault
        web=wx.html2.WebView.New(parent, backend=backend)
        web.Bind(wx.html2.EVT_WEBVIEW_NAVIGATING, self.OnNavigating)
        web.Bind(wx.html2.EVT_WEBVIEW_NAVIGATED, self.OnNavigated)
        web.Bind(wx.html2.EVT_WEBVIEW_NEWWINDOW, self.OnNewWindow)
        return web

    # Go to a URL: a PDF opens in the viewer; anything else in the browser.
    def Go(self, url: str) -> None:
        url=url.strip()
        if url == "":
            return
        if "://" not in url:
            url="https:"+url if url.startswith("//") else "https://"+url
        if IsPdfURL(url):
            self.OpenPdf(url)
        else:
            self._ShowBrowser()
            self._web.LoadURL(url)

    # A link to a PDF is not followed in the browser: the PDF is opened in the viewer instead.
    def OnNavigating(self, event) -> None:
        url=event.GetURL()
        if IsPdfURL(url):
            event.Veto()
            wx.CallAfter(self.OpenPdf, url)

    def OnNavigated(self, event) -> None:
        if self._doc is None:
            self.tAddress.SetValue(event.GetURL())

    # A link that would open a new window (target="_blank") opens here instead.
    def OnNewWindow(self, event) -> None:
        wx.CallAfter(self.Go, event.GetURL())

    def OnAddressEnter(self, event) -> None:
        self.Go(self.tAddress.GetValue())

    def OnBack(self, event) -> None:
        if self._doc is not None:
            self._ShowBrowser()
        elif self._web.CanGoBack():
            self._web.GoBack()

    def _ShowBrowser(self) -> None:
        self._CloseDoc()
        self._book.SetSelection(0)
        self.bUse.Enable(False)
        self.tStatus.SetLabel("Browse to a PDF and click its link to open it here.")
        try:
            self.tAddress.SetValue(self._web.GetCurrentURL())
        except Exception:
            pass


    # ---------------- the PDF viewer ----------------
    def _MakePdfViewer(self, parent) -> wx.Window:
        panel=wx.Panel(parent)
        self.bPrev=wx.Button(panel, label="< Prev")
        self.bNext=wx.Button(panel, label="Next >")
        self.spinPage=wx.SpinCtrl(panel, min=1, max=1, initial=1, size=(80, -1), style=wx.SP_ARROW_KEYS|wx.TE_PROCESS_ENTER)
        self.tOf=wx.StaticText(panel, label="of 1")
        self.bPrev.Bind(wx.EVT_BUTTON, lambda e: self.ShowPage(self._page-1))
        self.bNext.Bind(wx.EVT_BUTTON, lambda e: self.ShowPage(self._page+1))
        self.spinPage.Bind(wx.EVT_SPINCTRL, lambda e: self.ShowPage(self.spinPage.GetValue()-1))
        self.spinPage.Bind(wx.EVT_TEXT_ENTER, lambda e: self.ShowPage(self.spinPage.GetValue()-1))
        nav=wx.BoxSizer(wx.HORIZONTAL)
        nav.Add(self.bPrev, 0, wx.RIGHT, 6)
        nav.Add(wx.StaticText(panel, label="Page"), 0, wx.ALIGN_CENTER_VERTICAL|wx.RIGHT, 4)
        nav.Add(self.spinPage, 0, wx.ALIGN_CENTER_VERTICAL|wx.RIGHT, 4)
        nav.Add(self.tOf, 0, wx.ALIGN_CENTER_VERTICAL|wx.RIGHT, 6)
        nav.Add(self.bNext, 0)

        self._scroller=wx.ScrolledWindow(panel, style=wx.VSCROLL|wx.HSCROLL)
        self._scroller.SetScrollRate(20, 20)
        self._scroller.SetBackgroundColour(wx.Colour(128, 128, 128))
        self._bitmap=wx.StaticBitmap(self._scroller)
        self._scroller.Bind(wx.EVT_SIZE, self.OnViewerSize)
        self._lastWidth=0

        sizer=wx.BoxSizer(wx.VERTICAL)
        sizer.Add(nav, 0, wx.ALIGN_CENTER_HORIZONTAL|wx.ALL, 4)
        sizer.Add(self._scroller, 1, wx.EXPAND)
        panel.SetSizer(sizer)
        return panel

    # Download a PDF and show it, at the page its URL names ("#page=N") or else the first.
    def OpenPdf(self, url: str) -> None:
        import fitz
        pdfURL=StripFragment(url)
        if self._doc is None or pdfURL != self._pdfURL:
            try:
                with ModalDialogManager(ProgressMessage2, f"Downloading {pdfURL.rsplit('/', 1)[-1]}", parent=self) as pm:
                    data=DownloadPdf(pdfURL, pm)
                doc=fitz.open(stream=data, filetype="pdf")
            except Exception as e:
                LogError(f"PdfPagePicker: could not open '{pdfURL}': {e}")
                wx.MessageBox(f"Could not open the PDF\n{pdfURL}\n\n{e}", "Link to a PDF page", wx.OK|wx.ICON_ERROR, parent=self)
                return
            if doc.page_count == 0:
                wx.MessageBox(f"The PDF has no pages:\n{pdfURL}", "Link to a PDF page", wx.OK|wx.ICON_ERROR, parent=self)
                doc.close()
                return
            self._CloseDoc()
            self._doc=doc
            self._pdfURL=pdfURL
            self.spinPage.SetRange(1, doc.page_count)
            self.tOf.SetLabel(f"of {doc.page_count}")
        self.tAddress.SetValue(pdfURL)
        self._book.SetSelection(1)
        self.bUse.Enable(True)
        self._lastWidth=0
        self.ShowPage(PageFromURL(url)-1)

    def _CloseDoc(self) -> None:
        if self._doc is not None:
            self._doc.close()
        self._doc=None
        self._pdfURL=""
        self._page=0

    # Show page n (0-based; clipped to the document), scaled to fit the viewer's width.
    def ShowPage(self, n: int) -> None:
        import fitz
        if self._doc is None:
            return
        n=max(0, min(n, self._doc.page_count-1))
        self._page=n
        self.spinPage.SetValue(n+1)
        self.bPrev.Enable(n > 0)
        self.bNext.Enable(n < self._doc.page_count-1)
        self.tStatus.SetLabel(f"Page {n+1} of {self._doc.page_count}:  {self.ChosenURL()}")

        width=max(200, self._scroller.GetClientSize().width-20)
        self._lastWidth=width
        page=self._doc[n]
        zoom=width/page.rect.width
        pix=page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        self._bitmap.SetBitmap(wx.Bitmap.FromBuffer(pix.width, pix.height, pix.samples))
        self._bitmap.SetPosition(wx.Point(10, 10))
        self._scroller.SetVirtualSize(pix.width+20, pix.height+20)
        self._scroller.Scroll(0, 0)

    # Re-fit the page when the viewer's width changes
    def OnViewerSize(self, event) -> None:
        event.Skip()
        if self._doc is not None and abs(self._scroller.GetClientSize().width-20-self._lastWidth) > 4:
            wx.CallAfter(self.ShowPage, self._page)

    # In the viewer, PageUp/PageDown and the left/right arrows turn pages, and Home/End go to the first/last.
    def OnCharHook(self, event) -> None:
        if self._doc is not None and not self.tAddress.HasFocus() and not self.spinPage.HasFocus():
            key=event.GetKeyCode()
            if key in (wx.WXK_PAGEDOWN, wx.WXK_RIGHT):
                self.ShowPage(self._page+1); return
            if key in (wx.WXK_PAGEUP, wx.WXK_LEFT):
                self.ShowPage(self._page-1); return
            if key == wx.WXK_HOME:
                self.ShowPage(0); return
            if key == wx.WXK_END:
                self.ShowPage(self._doc.page_count-1); return
        event.Skip()


    # ---------------- the result ----------------
    # The link to the page shown, or "" while browsing.
    def ChosenURL(self) -> str:
        return PageURL(self._pdfURL, self._page+1) if self._doc is not None else ""

    def OnUseThisPage(self, event) -> None:
        self.Result=self.ChosenURL()
        if self.Result:
            self.EndModal(wx.ID_OK)

    def Destroy(self) -> bool:
        self._CloseDoc()
        return wx.Dialog.Destroy(self)
