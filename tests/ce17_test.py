# CE-17: RMB row actions must use the selection only when the right-click lands INSIDE it; a click outside
# acts on just that row. Delete Row must also not clamp a padding-only selection onto the last real row.
# Exercised via OnPopupDeleteRow (ConInstanceFrame) and OnPopupDeleteConPage (ConSeriesFrame) with a stubbed
# grid selection. The two Move handlers share the identical selection block (verified by inspection).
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

from ConSeries import Con

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

def FileRow(name):
    r=CI.ConInstanceRow(); r.DisplayTitle=name; r.SiteFilename=name+".pdf"; return r

def StubSel(grid, has, top=0, bottom=0, clicked=0):
    grid.HasSelection=lambda: has
    grid.LocateSelection=lambda: (top, 0, bottom, 0)
    grid.clickedRow=clicked

def NewConDialog(names):
    FakeFTP.files={}; FakeFTP.cwd="/"
    d=CF.ConInstanceDialogClass("/S", "S", "Con", "", "", Create=True)
    d.Datasource.Rows=[FileRow(n) for n in names]
    d._grid.RefreshWxGridFromDatasource()
    return d

def remaining(d):
    return [r.DisplayTitle for r in d.Datasource.Rows if r.DisplayTitle]

# ===== Delete Row: click INSIDE the selection acts on the whole selection =====
d=NewConDialog(["A","B","C","D","E"])
StubSel(d._grid, True, top=1, bottom=3, clicked=2)   # selection B,C,D; click on C (inside)
d.OnPopupDeleteRow(None)
Check("delete, click inside selection -> deletes the whole selection (B,C,D)", remaining(d) == ["A","E"])

# ===== Delete Row: click OUTSIDE the selection acts on just the clicked row =====
d=NewConDialog(["A","B","C","D","E"])
StubSel(d._grid, True, top=1, bottom=3, clicked=0)   # selection B,C,D; click on A (outside)
d.OnPopupDeleteRow(None)
Check("delete, click outside selection -> deletes only the clicked row (A)", remaining(d) == ["B","C","D","E"])

# ===== Delete Row: a padding-only selection + click in padding deletes nothing (no clamp) =====
d=NewConDialog(["A","B","C","D","E"])
StubSel(d._grid, True, top=5, bottom=7, clicked=6)   # all beyond the 5 real rows
d.OnPopupDeleteRow(None)
Check("delete, padding-only selection -> no row deleted (not clamped onto the last real row)", remaining(d) == ["A","B","C","D","E"])

# ===== Delete Row: no selection -> the clicked row =====
d=NewConDialog(["A","B","C","D","E"])
StubSel(d._grid, False, clicked=2)
d.OnPopupDeleteRow(None)
Check("delete, no selection -> deletes the clicked row (C)", remaining(d) == ["A","B","D","E"])

# ===== Delete Convention Page (ConSeriesFrame): inside vs outside =====
def NewSeries(names):
    FakeFTP.files={"/S/index.html": "<html><body><fanac-table><ul></ul></fanac-table></body></html>"}; FakeFTP.cwd="/"
    f=CS.ConSeriesFrame("", "S", ["S"], show=False)
    f.Datasource.Rows=[Con(Name=n, URL="") for n in names]   # unlinked -> deletion does no server stitching
    f._grid.RefreshWxGridFromDatasource()
    return f

def rnames(f): return [r.Name for r in f.Datasource.Rows if r.Name]

f=NewSeries(["A","B","C","D","E"])
StubSel(f._grid, True, top=1, bottom=3, clicked=2)   # inside
f.OnPopupDeleteConPage(None)
Check("delete con page, click inside selection -> deletes the selection (B,C,D)", rnames(f) == ["A","E"])

f=NewSeries(["A","B","C","D","E"])
StubSel(f._grid, True, top=1, bottom=3, clicked=4)   # click E, outside selection B,C,D
f.OnPopupDeleteConPage(None)
Check("delete con page, click outside selection -> deletes only the clicked row (E)", rnames(f) == ["A","B","C","D"])

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
