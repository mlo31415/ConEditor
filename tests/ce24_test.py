# CE-24: Convention.__getitem__ raises on a bad index; double-click past the data does nothing; a cancelled
# new-series insert leaves no blank row (and a created one is kept).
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
    def AppendString(self, f, s): return True
    def GetEditor(self): return "test"
    def LoggingOff(self): pass
    @property
    def LastMessage(self): return ""

import wx
app=wx.App()
import ConInstance as CI, ConInstanceDeltaTracker as CT, ConInstanceFrame as CF, ConSeriesFrame as CS, ConEditorFrame as CE
for mod in (CI, CT, CF, CS, CE):
    mod.FTP=FakeFTP
class FakePM:
    def __init__(self, *a, **k): pass
    def Update(self, *a, **k): pass
    def Destroy(self): pass
CF.ProgressMessage2=FakePM; CS.ProgressMessage2=FakePM; CE.ProgressMessage2=FakePM
wx.MessageBox=lambda *a, **k: wx.OK
CE.ConEditorFrame.Show=lambda self, *a, **k: None

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

# ---- 1: Convention.__getitem__ ----
from ConEditorFrame import Convention
c=Convention(); c.Name="Alpha"
Check("Convention[0] returns the name", c[0] == "Alpha")
Check("Convention['Convention'] returns the name", c["Convention"] == "Alpha")
raised=False
try:
    _=c[1]
except KeyError:
    raised=True
Check("Convention[bad index] raises KeyError (was an error string)", raised)

# ---- a fake ConSeriesFrame the new-series flow opens ----
class FakeCSF:
    name="NewSeries"; modal=wx.OK
    def __init__(self, *a, **k):
        self.Seriesname=FakeCSF.name; self._isNewSeriesPage=False; self._uploaded=False
        self.tConSeries=type("T", (), {"GetValue": lambda s: FakeCSF.name})()
    def ShowModal(self): return FakeCSF.modal
    def SeriesRollupDoneVersions(self): return (0, 0, 0)
    def Destroy(self): pass
CE.ConSeriesFrame=FakeCSF

def NewMain():
    FakeFTP.files={"/index.html": '<html><body><fanac-table><ul><li><a href="./Alpha/index.html">Alpha</a></li></ul></fanac-table></body></html>'}
    FakeFTP.cwd="/"
    m=CE.ConEditorFrame(None)
    m.RefreshWindow=lambda *a, **k: None
    m.UploadMainConlist=lambda *a, **k: None
    return m

# ---- 2: double-click past the real rows does nothing ----
m=NewMain()
calls={"n": 0}
m.EditConSeries=lambda *a, **k: calls.__setitem__("n", calls["n"]+1)
m._grid.OnGridCellDoubleClick=lambda e: setattr(m._grid, "clickedRow", e.GetRow())
class Ev:
    def __init__(self, r): self._r=r
    def GetRow(self): return self._r
m.OnGridCellDoubleClick(Ev(m.Datasource.NumRows))     # the first blank row (== NumRows)
Check("double-click on the first blank row does not open the editor", calls["n"] == 0)
m.OnGridCellDoubleClick(Ev(0))                          # a real row
Check("double-click on a real row opens the editor", calls["n"] == 1)

# ---- 3: cancelled new-series insert leaves no blank row ----
m=NewMain()
base=m.Datasource.NumRows                 # 1 (Alpha)
m._grid.clickedRow=base                    # append position
FakeCSF.name=""                            # user cancels the name prompt
m.OnPopupInsertConSeries(None)
Check("cancelled new series leaves no blank row", m.Datasource.NumRows == base and [r.Name for r in m.Datasource.Rows] == ["Alpha"])

# ---- 4: a created new series is kept ----
m=NewMain()
base=m.Datasource.NumRows
m._grid.clickedRow=base
FakeCSF.name="Boskone"; FakeCSF.modal=wx.OK
m.OnPopupInsertConSeries(None)
Check("a named/created new series row is kept", any(r.Name == "Boskone" for r in m.Datasource.Rows))

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
