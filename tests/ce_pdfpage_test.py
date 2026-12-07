# "Link to PDF Page...": browse to a PDF, pick a page, and the row becomes a link to "<pdf>#page=N".
# The browser is stubbed out (no Edge window in a test) and the PDF "download" returns a PDF made here.
from cefake import *
import fitz
import PdfPagePicker as PP
from Settings import Settings
from ConInstance import ConInstanceRow

# ---------------- the URL helpers ----------------
Check("IsPdfURL: plain", PP.IsPdfURL("https://fanac.org/fanzines/X/x01.pdf"))
Check("IsPdfURL: with #page and upper case", PP.IsPdfURL("https://fanac.org/X/X01.PDF#page=3"))
Check("IsPdfURL: an html page is not", not PP.IsPdfURL("https://fanac.org/fanzines/X/index.html") and not PP.IsPdfURL("https://fanac.org/x.pdf.html"))
Check("PageFromURL: #page=7", PP.PageFromURL("https://f/x.pdf#page=7") == 7)
Check("PageFromURL: among other parameters", PP.PageFromURL("https://f/x.pdf#view=Fit&page=4") == 4)
Check("PageFromURL: none -> 1", PP.PageFromURL("https://f/x.pdf") == 1 and PP.PageFromURL("https://f/x.pdf#page=0") == 1)
Check("PageURL replaces any fragment", PP.PageURL("https://f/x.pdf#view=Fit", 12) == "https://f/x.pdf#page=12")

# ---------------- the picker's PDF viewer (browser stubbed) ----------------
def MakePdf(n: int) -> bytes:
    doc=fitz.open()
    for i in range(n):
        doc.new_page().insert_text((72, 72), f"Page {i+1}")
    data=doc.tobytes(); doc.close()
    return data

class FakeWeb(wx.Panel):
    def __init__(self, parent):
        wx.Panel.__init__(self, parent); self.loaded=[]
    def LoadURL(self, url): self.loaded.append(url)
    def GetCurrentURL(self): return self.loaded[-1] if self.loaded else ""
    def CanGoBack(self): return False

downloads=[]
def FakeDownload(url, pm=None):
    downloads.append(url); return MakePdf(3)
PP.DownloadPdf=FakeDownload
PP.ProgressMessage2=FakePM
PP.wx.MessageBox=FakeMessageBox
PP.PdfPagePickerDialog._MakeBrowser=lambda self, parent: FakeWeb(parent)

d=PP.PdfPagePickerDialog(None, "https://fanac.org/fanzines/Classic_Fanzines.html")
Check("picker: starts in the browser at the start URL", d._web.loaded == ["https://fanac.org/fanzines/Classic_Fanzines.html"] and d._book.GetSelection() == 0)
Check("picker: 'Use this page' is off while browsing", not d.bUse.IsEnabled() and d.ChosenURL() == "")

class FakeNav:
    def __init__(self, url): self._url=url; self.vetoed=False
    def GetURL(self): return self._url
    def Veto(self): self.vetoed=True
ev=FakeNav("https://fanac.org/fanzines/X/index.html")
d.OnNavigating(ev)
Check("picker: an html link is followed in the browser", not ev.vetoed)
ev=FakeNav("https://fanac.org/fanzines/X/x01.pdf")
d.OnNavigating(ev)
Check("picker: a PDF link is not followed in the browser", ev.vetoed)

d.OpenPdf("https://fanac.org/fanzines/X/x01.pdf#page=2")
Check("picker: the PDF is downloaded without its fragment", downloads == ["https://fanac.org/fanzines/X/x01.pdf"])
Check("picker: it opens at the page the URL names", d._book.GetSelection() == 1 and d._page == 1 and d.spinPage.GetValue() == 2)
Check("picker: 'Use this page' is on", d.bUse.IsEnabled())
Check("picker: a page is shown", d._bitmap.GetBitmap().IsOk() and d._bitmap.GetBitmap().GetWidth() > 0)
d.ShowPage(d._page+1)
Check("picker: Next -> page 3", d.ChosenURL() == "https://fanac.org/fanzines/X/x01.pdf#page=3" and not d.bNext.IsEnabled())
d.ShowPage(99)
Check("picker: past the end is clipped to the last page", d._page == 2)
d.ShowPage(-5)
Check("picker: before the start is clipped to the first", d._page == 0 and not d.bPrev.IsEnabled())
d.OpenPdf("https://fanac.org/fanzines/X/x01.pdf#page=3")
Check("picker: re-opening the same PDF doesn't download it again", len(downloads) == 1 and d._page == 2)
d.EndModal=lambda *a: None
d.OnUseThisPage(None)
Check("picker: 'Use this page' returns the page's link", d.Result == "https://fanac.org/fanzines/X/x01.pdf#page=3")
d.OnBack(None)
Check("picker: Back from a PDF returns to the browser", d._book.GetSelection() == 0 and d._doc is None and not d.bUse.IsEnabled())
d.Destroy()

# A PDF that can't be fetched reports it and stays in the browser
def FailDownload(url, pm=None): raise OSError("HTTP Error 403: Forbidden")
PP.DownloadPdf=FailDownload
msgboxes.clear()
d=PP.PdfPagePickerDialog(None, "https://fanac.org/fanzines/X/bad.pdf")
Check("picker: a failed download is reported", any("403" in m for m in msgboxes) and d._doc is None and d._book.GetSelection() == 0)
d.Destroy()
PP.DownloadPdf=FakeDownload

# ---------------- the con-page RMB item (the picker dialog stubbed) ----------------
picked={"url": "", "ok": True, "start": None}
class FakePicker:
    def __init__(self, parent, startURL):
        picked["start"]=startURL; self.Result=picked["url"]
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def ShowModal(self): return wx.ID_OK if picked["ok"] else wx.ID_CANCEL
CF.PdfPagePickerDialog=FakePicker

def Setup():
    Reset()
    ci=CI.ConInstance("/S", "S", "Con"); ci.ConInstanceRows=[]
    assert ci.Upload("Con")
    d=CF.ConInstanceDialogClass("/S", "S", "Con", "", "", Create=False)
    r=ConInstanceRow(); r.DisplayTitle="Hyphen 5, page 3"
    d.Datasource.Rows=[r]
    d._grid.clickedRow=0
    return d, r

PDFPAGE="https://fanac.org/fanzines/Hyphen/Hyphen05.pdf#page=3"
Settings().Dict.pop("PDF page picker start URL", None)
d, r=Setup()
picked.update(url=PDFPAGE, ok=True)
d.OnPopupLinkToPdfPage(None)
Check("rmb: with no setting, the picker starts at Classic Fanzines", picked["start"] == "https://fanac.org/fanzines/Classic_Fanzines.html")
Check("rmb: the row becomes a link to the page", r.IsLinkRow and r.SiteFilename == PDFPAGE)
Check("rmb: the row keeps its display text", r.DisplayTitle == "Hyphen 5, page 3")

Settings().Dict["PDF page picker start URL"]="https://fanac.org/fanzines/Hyphen/"
d, r=Setup()
d.OnPopupLinkToPdfPage(None)
Check("rmb: the start URL comes from the settings file", picked["start"] == "https://fanac.org/fanzines/Hyphen/")
Settings().Dict.pop("PDF page picker start URL", None)

d, r=Setup()
picked.update(ok=False)
d.OnPopupLinkToPdfPage(None)
Check("rmb: Cancel leaves the row alone", not r.IsLinkRow and r.SiteFilename == "")
picked.update(ok=True)

# The link survives an upload and a fresh download of the page
d, r=Setup()
d.OnPopupLinkToPdfPage(None)
ci=CI.ConInstance("/S", "S", "Con"); ci.ConInstanceRows=d.Datasource.Rows
assert ci.Upload("Con")
page=FakeFTP.files["/S/Con/index.html"]
# (FormatLink adds "&view=Fit" to every PDF link, as it always has; the browser still opens at page 3)
Check("round trip: the page links to the PDF page", 'href="https://fanac.org/fanzines/Hyphen/Hyphen05.pdf#page=3&view=Fit"' in page)
ci2=CI.ConInstance("/S", "S", "Con")
Check("round trip: the page downloads", ci2.Download())
rr=ci2.ConInstanceRows[0] if ci2.ConInstanceRows else None
Check("round trip: still a link row to the same page", rr is not None and rr.IsLinkRow and "//fanac.org/fanzines/Hyphen/Hyphen05.pdf#page=3" in rr.SiteFilename)
Check("round trip: display text kept", rr is not None and rr.DisplayTitle == "Hyphen 5, page 3")
# A second save and load changes nothing (no "&view=Fit" piling up)
assert ci2.Upload("Con")
ci3=CI.ConInstance("/S", "S", "Con"); assert ci3.Download()
Check("round trip: a second save is stable", ci3.ConInstanceRows[0].SiteFilename == rr.SiteFilename and FakeFTP.files["/S/Con/index.html"].count("view=Fit") == 1)

Done()
