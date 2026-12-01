# CE-11: a link row's href must round-trip without the "&" drifting (&amp; -> &amp;amp; -> ...), and an
# already-drifted page must be repaired. Plus the rolled-in bug: Con.__hash__ must include _link so a
# link-only edit on a ConSeries row counts as "unsaved". In-memory fake server; no network.
import os, sys, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def Norm(p):
    p=re.sub("/+", "/", "/"+p)
    return p if p == "/" else p.rstrip("/")

class FakeFTP:
    files: dict={}
    cwd: str="/"
    def _Abs(self, p): return Norm(p) if p.startswith("/") else Norm(FakeFTP.cwd+"/"+p)
    def SetDirectory(self, d, Create=False):
        if d: FakeFTP.cwd=self._Abs(d)
        return True
    def CWD(self, d): return self.SetDirectory(d)
    def FileExists(self, p): return self._Abs(p) in FakeFTP.files
    def PathExists(self, p): return self.FileExists(p)
    def GetFileAsString(self, directory, fname, TestLoad=False):
        self.SetDirectory(directory); return FakeFTP.files.get(self._Abs(fname))
    def PutFileAsString(self, directory, fname, s, create=False):
        FakeFTP.files[Norm(self._Abs(directory if directory else "/")+"/"+fname)]=s; return True
    def BackupServerFile(self, p): return True
    def MKD(self, p): return True
    def AppendString(self, f, s): return True
    def GetEditor(self): return "test"
    def LoggingOff(self): pass
    @property
    def LastMessage(self): return ""

import wx
app=wx.App()
import ConInstance as CI, ConInstanceDeltaTracker as CT, ConInstanceFrame as CF, ConSeriesFrame as CS
for mod in (CI, CT, CF, CS):
    mod.FTP=FakeFTP
class FakePM:
    def __init__(self, *a, **k): pass
    def Update(self, *a, **k): pass
    def Destroy(self): pass
CF.ProgressMessage2=FakePM; CS.ProgressMessage2=FakePM
wx.MessageBox=lambda *a, **k: wx.OK

from ConSeries import Con, ConSeries
from HelpersPackage import FindBracketedText2

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

HREF="//example.com/x?a=1&b=2"          # the clean foreign URL (one real ampersand)
TITLE="Example & Co"

def BuildPageWithLink():
    FakeFTP.files={}; FakeFTP.cwd="/"
    ci=CI.ConInstance("/SeriesA", "SeriesA", "Alpha")
    r=CI.ConInstanceRow(); r.IsLinkRow=True; r.DisplayTitle=TITLE; r.SiteFilename=HREF
    ci.ConInstanceRows=[r]
    assert ci.Upload("Alpha"), "could not build the link page"
    return FakeFTP.files["/SeriesA/Alpha/index.html"]

def DownloadLinkRow():
    ci=CI.ConInstance("/SeriesA", "SeriesA", "Alpha")
    assert ci.Download(), "could not download the link page"
    lrs=[r for r in ci.ConInstanceRows if r.IsLinkRow]
    assert len(lrs) == 1, f"expected one link row, got {len(lrs)}"
    return ci, lrs[0]

# ---- 1: a freshly written link page escapes the ampersand exactly once ----
page1=BuildPageWithLink()
Check("upload writes the ampersand escaped exactly once (href has &amp; not &amp;amp;)",
      "&amp;b=2" in page1 and "&amp;amp;" not in page1)

# ---- 2: download recovers the clean URL and display text ----
ci, lr=DownloadLinkRow()
Check("download recovers the href fully unescaped (one real '&')", lr.SiteFilename == HREF)
Check("download recovers the display text unescaped", lr.DisplayTitle == TITLE)

# ---- 3: re-upload is byte-identical -- no drift across a full cycle ----
assert ci.Upload("Alpha")
page2=FakeFTP.files["/SeriesA/Alpha/index.html"]
Check("a download/upload cycle leaves index.html byte-identical (no & drift)", page2 == page1)

# ---- 4: a SECOND full cycle is still stable ----
ci2, lr2=DownloadLinkRow()
Check("second-cycle download still yields the clean URL", lr2.SiteFilename == HREF)
assert ci2.Upload("Alpha")
Check("second-cycle re-upload still byte-identical", FakeFTP.files["/SeriesA/Alpha/index.html"] == page1)

# ---- 5: an ALREADY-DRIFTED page (&amp;amp;) is repaired on the next cycle ----
tbl, _=FindBracketedText2(page1, "fanac-table", caseInsensitive=True)
drifted=page1.replace("&amp;b=2", "&amp;amp;b=2")      # simulate an old doubly-escaped save
FakeFTP.files["/SeriesA/Alpha/index.html"]=drifted
ci3, lr3=DownloadLinkRow()
Check("a doubly-escaped href is read back as one clean '&' (repair)", lr3.SiteFilename == HREF)
assert ci3.Upload("Alpha")
Check("re-uploading the repaired row collapses back to a single &amp;",
      "&amp;amp;" not in FakeFTP.files["/SeriesA/Alpha/index.html"])

# ================= rolled-in bug: _link is now part of Con.__hash__ =================
base=Con(Name="Alpha", URL="index.html")
h0=base.Signature()
c=Con(Name="Alpha", URL="index.html"); c._link="https://example.com/x?a=1&b=2"
Check("changing a ConSeries row's _link now changes its signature", c.Signature() != h0)

f=None
cl=ConSeries(); cl.Rows=[Con(Name="Alpha", URL="index.html")]
s0=cl.Signature(); cl.Rows[0]._link="//somewhere"
Check("editing a row's link changes the whole ConSeries signature", cl.Signature() != s0)

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
