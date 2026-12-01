# CE-14: prev/next navigation.
#  1) button text is unescaped on download, so a neighbour name with '&' round-trips (no re-escape drift).
#  4) the "no neighbour" placeholder (first/last, and legacy (first)/(last)) is not read back as a con name.
#  2) GetPrevNext skips cross-link rows (their page lives in another series).
#  3) Unlink and Delete regenerate the former neighbours so they point at each other across the gap
#     (since CE-28, when the series page is uploaded -- not at once).
# In-memory fake server; no network, no window shown.
import os, sys, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def Norm(p):
    p=re.sub("/+", "/", "/"+p)
    return p if p == "/" else p.rstrip("/")

class FakeFTP:
    files: dict={}; cwd: str="/"; dirs: set=set()
    @staticmethod
    def _IsDir(p): return p == "/" or p in FakeFTP.dirs or any(k.startswith(p+"/") for k in FakeFTP.files)
    @staticmethod
    def _Abs(p): return Norm(p) if p.startswith("/") else Norm(FakeFTP.cwd+"/"+p)
    def SetDirectory(self, d, Create=False):
        if d is None or d == "": return True
        p=self._Abs(d)
        if not self._IsDir(p) and not Create: return False
        FakeFTP.cwd=p; return True
    def CWD(self, d): return self.SetDirectory(d)
    def FileExists(self, p):
        p=self._Abs(p); return p in FakeFTP.files or self._IsDir(p)
    def PathExists(self, p): return self.FileExists(p)
    def GetFileAsString(self, directory, fname, TestLoad=False):
        if not self.SetDirectory(directory): return None
        return FakeFTP.files.get(self._Abs(fname))
    def PutFileAsString(self, directory, fname, s, create=False):
        FakeFTP.files[Norm(self._Abs(directory if directory else "/")+"/"+fname)]=s; return True
    def BackupServerFile(self, p): return True
    def MKD(self, p): FakeFTP.dirs.add(self._Abs(p)); return True
    def DeleteDir(self, d):
        p=self._Abs(d)
        for k in [k for k in FakeFTP.files if k == p or k.startswith(p+"/")]: del FakeFTP.files[k]
        FakeFTP.dirs.discard(p); return True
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

from ConSeries import Con

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

# ================= sub-issues 1 & 4: button text round-trips; placeholders are not con names =================
FakeFTP.files={}; FakeFTP.dirs=set(); FakeFTP.cwd="/"
ci=CI.ConInstance("/S", "S", "Mid")
ci.ConInstanceRows=[]
ci.PrevConInstanceName="A & B"      # a neighbour whose name contains an ampersand
ci.NextConInstanceName=""           # no next -> placeholder
assert ci.Upload("Mid")
page=FakeFTP.files["/S/Mid/index.html"]
Check("upload escapes the neighbour name in the button text exactly once", "A &amp; B" in page and "&amp;amp;" not in page)
Check("the empty next button is written as the 'last' placeholder", ">last</button>" in page)

ci2=CI.ConInstance("/S", "S", "Mid")
assert ci2.Download()
Check("download unescapes the prev neighbour name (one real '&')", ci2.PrevConInstanceName == "A & B")
Check("download does NOT read the 'last' placeholder as a next con", ci2.NextConInstanceName == "")
assert ci2.Upload("Mid")
Check("a download/upload cycle leaves the page byte-identical (no & drift)", FakeFTP.files["/S/Mid/index.html"] == page)

# legacy "(first)"/"(last)" placeholders (older pages) must also be ignored
cipl=CI.ConInstance("/S", "S", "Solo"); cipl.ConInstanceRows=[]
cipl.PrevConInstanceName=""; cipl.NextConInstanceName=""     # both empty -> "first"/"last" placeholders
assert cipl.Upload("Solo")
legacy=FakeFTP.files["/S/Solo/index.html"].replace(">first</button>", ">(first)</button>").replace(">last</button>", ">(last)</button>")
FakeFTP.files["/S/Solo/index.html"]=legacy
ci3=CI.ConInstance("/S", "S", "Solo")
assert ci3.Download()
Check("legacy '(first)' placeholder is treated as no prev", ci3.PrevConInstanceName == "")
Check("legacy '(last)' placeholder is treated as no next", ci3.NextConInstanceName == "")

# ================= sub-issue 2: GetPrevNext skips cross-link rows =================
f=CS.ConSeriesFrame("", "S", ["S"], show=False)
f.Datasource.Rows=[Con(Name="A", URL="index.html"),
                   Con(Name="X", URL="../Other/T/index.html"),   # a cross-link (its page lives in series Other)
                   Con(Name="B", URL="index.html")]
iA, iX, iB=0, 1, 2
Check("A's next skips the cross-link and is B", f.GetPrevNext(iA) == ("", "B"))
Check("B's prev skips the cross-link and is A", f.GetPrevNext(iB) == ("A", ""))

# ================= sub-issue 3: Unlink and Delete stitch the gap =================
def BuildSeries():
    FakeFTP.files={}; FakeFTP.dirs=set(); FakeFTP.cwd="/"
    s=CS.ConSeriesFrame("", "S", ["S"], show=False)
    s.Datasource.Rows=[Con(Name=n, URL="index.html") for n in ("A", "Mid", "B")]
    assert s.UploadConSeries()
    for con, prev, nxt in [("A", "", "Mid"), ("Mid", "A", "B"), ("B", "Mid", "")]:
        ci=CI.ConInstance("/S", "S", con); ci.ConInstanceRows=[]
        ci.PrevConInstanceName=prev; ci.NextConInstanceName=nxt
        assert ci.Upload(con)
    return s

def Nav(con):
    return FakeFTP.files.get(f"/S/{con}/index.html", "")

# Since CE-28 the stitch is deferred: nothing changes on the server until the series page is uploaded.
# --- Unlink Mid ---
s=BuildSeries()
s._grid.clickedRow=1    # Mid
s.OnPopupUnlink(None)
Check("after unlinking Mid (before the series upload), A still points at Mid", "conpubs/S/Mid/index.html" in Nav("A"))
assert s.UploadConSeries()
Check("after unlinking Mid, A's next now points at B", "conpubs/S/B/index.html" in Nav("A"))
Check("after unlinking Mid, B's prev now points at A", "conpubs/S/A/index.html" in Nav("B"))
Check("A's next no longer points at the unlinked Mid", "conpubs/S/Mid/index.html" not in Nav("A"))
Check("B's prev no longer points at the unlinked Mid", "conpubs/S/Mid/index.html" not in Nav("B"))

# --- Delete Mid ---
s=BuildSeries()
s._grid.clickedRow=1
s.OnPopupDeleteConPage(None)
Check("after deleting Mid (before the series upload), B still points at Mid", "conpubs/S/Mid/index.html" in Nav("B"))
assert s.UploadConSeries()
Check("after deleting Mid, A's next now points at B", "conpubs/S/B/index.html" in Nav("A"))
Check("after deleting Mid, B's prev now points at A", "conpubs/S/A/index.html" in Nav("B"))
Check("neither neighbour still points at the deleted Mid",
      "conpubs/S/Mid/index.html" not in Nav("A") and "conpubs/S/Mid/index.html" not in Nav("B"))

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
