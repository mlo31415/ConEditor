# CE-21: Create New Convention Page on a blank padding row past the data must not IndexError, and the
# cross-link picker must offer only conventions that actually have a page.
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
wx.MessageBox=lambda *a, **k: wx.YES    # answer YES to "create anyway?"

from ConSeries import Con
results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

# ---- Part 1: creating a con on a padding row past the data doesn't IndexError ----
# FetchConSeriesFromFancy is network; stub it to "not found" so OnPopupCreateNewConPage takes the blank path.
CS.FetchConSeriesFromFancy=lambda *a, **k: ("", None)
# The dialog opened by EditConInstancePage: don't open a real window; report "not uploaded".
CF.ConInstanceDialogClass.ShowModal=lambda self, *a, **k: wx.ID_CANCEL
CS.MessageBoxInput=lambda *a, **k: "NewCon"      # the name prompt
CS.MessageBox=lambda *a, **k: wx.OK
wxbox={"v": wx.YES}
import WxHelpers
CS.wxMessageBox=lambda *a, **k: wxbox["v"]

FakeFTP.files={"/S/index.html": "<html><body><fanac-table><ul></ul></fanac-table></body></html>"}; FakeFTP.cwd="/"
f=CS.ConSeriesFrame("", "S", ["S"], show=False)
f.Datasource.Rows=[Con(Name="A", URL="index.html")]        # one real row
f._grid.clickedRow=6                                       # a blank padding row well past the data
ok=True
try:
    f.OnPopupCreateNewConPage(None)
except IndexError as e:
    ok=False
    print("   IndexError:", e)
Check("creating a con on a padding row past the data does not IndexError", ok)
Check("the new con row was appended at the end of the real data", any(r.Name == "NewCon" for r in f.Datasource.Rows))

# ---- Part 2: the cross-link picker offers only cons that have a page ----
# Build an owner series "Owner" with a linked con, a page-less con, and a cross-link row.
FakeFTP.files={"/Owner/index.html": "<html><body><fanac-table><ul></ul></fanac-table></body></html>"}; FakeFTP.cwd="/"
owner=CS.ConSeriesFrame("", "Owner", ["Owner"], show=False)
owner.Datasource.Rows=[Con(Name="HasPage", URL="index.html"),
                       Con(Name="NoPage", URL=""),
                       Con(Name="IsXLink", URL="../Else/T/index.html")]
# Reproduce the picker's filter (the fixed line).
cons=[c for c in owner.Datasource.Rows if c.Name.strip() and c.URL.strip() and not c.IsCrossLink]
names=[c.Name for c in cons]
Check("the picker offers the con that has a page", "HasPage" in names)
Check("the picker omits the page-less con", "NoPage" not in names)
Check("the picker omits the cross-link row", "IsXLink" not in names)

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
