# CE-19: the series-name box and the two Fancy-URL boxes must be read-only (editing them either retargets
# the upload to a new directory or is silently ignored). Boxes that are genuinely edited stay editable, and
# programmatic SetValue must still work. In-memory fake server; no network.
import os, sys, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def Norm(p):
    p=re.sub("/+", "/", "/"+p)
    return p if p == "/" else p.rstrip("/")
class FakeFTP:
    files: dict={}; cwd: str="/"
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

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

# ---- ConSeriesFrame: name + Fancy URL read-only; comments still editable ----
FakeFTP.files={"/S/index.html": "<html><body><fanac-table><ul></ul></fanac-table></body></html>"}; FakeFTP.cwd="/"
f=CS.ConSeriesFrame("", "S", ["S"], show=False)
Check("series: the series-name box is read-only", not f.tConSeries.IsEditable())
Check("series: the Fancy URL box is read-only", not f.tFancyURL.IsEditable())
Check("series: the comments box is still editable", f.tComments.IsEditable())
# programmatic set still works (download/creation populate these)
f.Seriesname="Renamed In Memory"
Check("series: programmatic SetValue still populates the read-only name box", f.Seriesname == "Renamed In Memory")
f.TextFancyURL="fancyclopedia.org/Foo"
Check("series: programmatic SetValue still populates the read-only Fancy box", f.TextFancyURL == "fancyclopedia.org/Foo")

# ---- ConInstanceDialogClass: Fancy URL and con-name box both read-only (the latter since CE-30) ----
FakeFTP.files={}; FakeFTP.cwd="/"
d=CF.ConInstanceDialogClass("/S", "S", "Con", "", "", Create=True)
Check("con: the Fancy URL box is read-only", not d.tConInstanceFancyURL.IsEditable())
Check("con: the con-name box is read-only (CE-30: renaming is done from the series page)", not d.tConInstanceName.IsEditable())
d.ConInstanceFancyURL="fancyclopedia.org/Con"
Check("con: programmatic SetValue still populates the read-only Fancy box", d.ConInstanceFancyURL == "fancyclopedia.org/Con")

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
