# CE-22: editing a file row's Site Name must keep dots in the NAME (e.g. "Program 2.5") and only preserve
# the original extension as a fixed suffix -- not drop everything after the last dot.
import os, sys, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def Norm(p):
    p=re.sub("/+", "/", "/"+p); return p if p == "/" else p.rstrip("/")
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
    def PutFileAsString(self, directory, fname, s, create=False): return True
    def BackupServerFile(self, p): return True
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
CF.ProgressMessage2=FakePM
wx.MessageBox=lambda *a, **k: wx.OK

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

FakeFTP.files={}; FakeFTP.cwd="/"
d=CF.ConInstanceDialogClass("/S", "S", "Con", "", "", Create=True)
sitecol=d.Datasource.ColHeaders.index("Site Name")

class Ev:
    def __init__(self, r, c): self._r=r; self._c=c
    def GetRow(self): return self._r
    def GetCol(self): return self._c

def EditSiteName(orig, typed):
    # one file row holding the ORIGINAL name; simulate the grid applying the user's typed value, then run the
    # real handler and return the resulting Site Name cell.
    r=CI.ConInstanceRow(); r.SiteFilename=orig; r.DisplayTitle=orig
    d.Datasource.Rows=[r]
    d.conInstanceDeltaTracker=CT.ConInstanceDeltaTracker()
    d._grid.OnGridCellChanged=lambda e: d.Datasource.__getitem__(0).__setitem__(sitecol, typed)  # grid writes the edit
    d.RefreshWindow=lambda *a, **k: None
    d.OnGridCellChanged(Ev(0, sitecol))
    return d.Datasource[0][sitecol]

Check("a dotted name keeps its dots, extension preserved ('Program 2.5' -> 'Program 2.5.pdf')",
      EditSiteName("orig.pdf", "Program 2.5") == "Program 2.5.pdf")
Check("a name already ending in the extension is left as-is",
      EditSiteName("orig.pdf", "Program 2.5.pdf") == "Program 2.5.pdf")
Check("a plain rename appends the original extension",
      EditSiteName("orig.pdf", "NewName") == "NewName.pdf")
Check("multiple dots in the name are all kept",
      EditSiteName("foo.pdf", "v1.2.3 draft") == "v1.2.3 draft.pdf")
Check("an extensionless original leaves the typed name untouched",
      EditSiteName("README", "My Notes.v2") == "My Notes.v2")

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
