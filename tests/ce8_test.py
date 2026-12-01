# CE-8: moving a con instance to another con series (OnPopupChangeConSeries).
# Everything is an in-memory fake server built from scratch; nothing touches fanac.org, no window is shown.
# Exercised: simple move, move-and-link, a blank-date con (the old crash), a con with a sub-page (now blocked),
# cross-link URL escaping, the helper frame being destroyed, and the "new series fails to save" safety.
import os, sys, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def Norm(p: str) -> str:
    p=re.sub("/+", "/", "/"+p)
    return p if p == "/" else p.rstrip("/")

class FakeFTP:
    files: dict={}
    cwd: str="/"
    dirs: set=set()
    failPutOf: str=""       # a path fragment; any upload/copy whose path contains it fails

    @staticmethod
    def _IsDir(p: str) -> bool:
        return p == "/" or p in FakeFTP.dirs or any(k.startswith(p+"/") for k in FakeFTP.files)
    @staticmethod
    def _Abs(p: str) -> str:
        return Norm(p) if p.startswith("/") else Norm(FakeFTP.cwd+"/"+p)

    def SetDirectory(self, newdir, Create=False):
        if newdir is None or newdir == "":
            return True
        p=self._Abs(newdir)
        if not self._IsDir(p) and not Create:
            return False
        FakeFTP.cwd=p
        return True
    def CWD(self, d): return self.SetDirectory(d)
    def FileExists(self, p):
        p=self._Abs(p)
        return p in FakeFTP.files or self._IsDir(p)
    def PathExists(self, p): return self.FileExists(p)
    def GetFileAsString(self, directory, fname, TestLoad=False):
        if not self.SetDirectory(directory):
            return None
        return FakeFTP.files.get(self._Abs(fname))
    def PutFileAsString(self, directory, fname, s, create=False):
        p=Norm(self._Abs(directory if directory else "/")+"/"+fname)
        if FakeFTP.failPutOf and FakeFTP.failPutOf in p:
            return False
        FakeFTP.files[p]=s
        return True
    def BackupServerFile(self, pathname): return True
    def MKD(self, p):
        FakeFTP.dirs.add(self._Abs(p))
        return True
    def Nlst(self, directory):
        p=self._Abs(directory)
        if not self._IsDir(p):
            return []
        names=set()
        for k in FakeFTP.files:
            if k.startswith(p+"/"):
                names.add(k[len(p)+1:].split("/")[0])    # immediate child (file or subdir name)
        return sorted(names)
    def CopyFile(self, oldpath, newpath, filename, Create=False):
        o=self._Abs(oldpath)+"/"+filename
        n=self._Abs(newpath)+"/"+filename
        if o not in FakeFTP.files:
            return False
        if FakeFTP.failPutOf and FakeFTP.failPutOf in n:
            return False
        FakeFTP.files[n]=FakeFTP.files[o]
        return True
    def DeleteDir(self, dirname):
        p=self._Abs(dirname)
        for k in [k for k in FakeFTP.files if k == p or k.startswith(p+"/")]:
            del FakeFTP.files[k]
        FakeFTP.dirs.discard(p)
        return True
    def AppendString(self, fname, s): return True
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
CS.ProgressMessage2=FakePM

from FanzineDateTime import FanzineDateRange
from ConSeries import Con

# ---- dialog stubs ----
boxes=[]
def FakeMessageBox(*a, **k):
    boxes.append(a[0])
    return wx.OK
wx.MessageBox=FakeMessageBox

yesno={"v": wx.ID_NO}
CS.wxMessageBox=lambda *a, **k: yesno["v"]           # the "Move-and-Link?" yes/no

pick={"v": ""}
class FakeSingleChoice:
    def __init__(self, *a, **k): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def ShowModal(self): return wx.ID_OK if pick["v"] else wx.ID_CANCEL
    def GetStringSelection(self): return pick["v"]
    def GetSelection(self): return 0
wx.SingleChoiceDialog=FakeSingleChoice

inputs={"v": []}
CS.MessageBoxInput=lambda *a, **k: (inputs["v"].pop(0) if inputs["v"] else "")

# Count how many ConSeriesFrames are Destroyed during a move, to prove the hidden helper doesn't leak.
_origDestroy=CS.ConSeriesFrame.Destroy
destroys={"n": 0}
def CountingDestroy(self, *a, **k):
    destroys["n"]+=1
    return _origDestroy(self, *a, **k)
CS.ConSeriesFrame.Destroy=CountingDestroy

results=[]
def Check(label, cond):
    results.append(bool(cond))
    print("PASS" if cond else "FAIL", label)

# ---- build a synthetic two-series world in memory ----
def MakeConPage(series, con, pdf="doc.pdf", subpage=None):
    ci=CI.ConInstance("/"+series, series, con)
    rows=[]
    r=CI.ConInstanceRow(); r.DisplayTitle=pdf; r.SiteFilename=pdf; r.Size=0.2; r.Pages=1
    rows.append(r)
    if subpage:
        sp=CI.ConInstanceRow(); sp.IsSubPageRow=True; sp.DisplayTitle=subpage; sp.SiteFilename=subpage
        rows.append(sp)
    ci.ConInstanceRows=rows
    assert ci.Upload(con), f"could not build {series}/{con}"
    FakeFTP.files["/"+series+"/"+con+"/"+pdf]="%PDF-"+con     # the PDF file itself, so Nlst/copy has something to move

def MakeSeries(series, cons):
    # cons: list of (name, datestr_or_None)
    s=CS.ConSeriesFrame("", series, ["SeriesA", "SeriesB"], show=False)
    s.Datasource.Rows=[]
    for name, datestr in cons:
        c=Con(Name=name, URL="index.html")
        c._dates=FanzineDateRange().Match(datestr) if datestr else None
        s.Datasource.Rows.append(c)
    assert s.UploadConSeries(), f"could not build series {series}"
    _origDestroy(s)
    for name, _ in cons:
        pass

def BuildWorld():
    FakeFTP.files={}; FakeFTP.dirs=set(); FakeFTP.cwd="/"; FakeFTP.failPutOf=""
    MakeSeries("SeriesA", [("Alpha", "2001"), ("Beta", None), ("Gamma", "2003"), ("SubCon", "2004")])
    MakeSeries("SeriesB", [("Mu", "2005")])
    for con, dates in [("Alpha", "2001"), ("Beta", None), ("Gamma", "2003")]:
        MakeConPage("SeriesA", con)
    MakeConPage("SeriesA", "SubCon", subpage="Inner")          # SubCon has a sub-page row
    MakeConPage("SeriesB", "Mu")
    return dict(FakeFTP.files)

def OpenSeriesA():
    s=CS.ConSeriesFrame("", "SeriesA", ["SeriesA", "SeriesB"], show=False)
    return s

def Click(frame, name):
    frame._grid.clickedRow=next(i for i, r in enumerate(frame.Datasource.Rows) if r.Name == name)

SEED=BuildWorld()
print(f"(built SeriesA={[r.Name for r in OpenSeriesA().Datasource.Rows]}, SeriesB=[Mu])\n")

# ================= 1: a simple move (Beta, which has a BLANK date -- the old crash) =================
FakeFTP.files=dict(SEED); FakeFTP.dirs=set(); FakeFTP.cwd="/"; FakeFTP.failPutOf=""
boxes.clear(); yesno["v"]=wx.ID_NO; pick["v"]="SeriesB"; inputs["v"]=[]
main=OpenSeriesA()
beta=next(r for r in main.Datasource.Rows if r.Name == "Beta")
Check("precondition: Beta's date really is blank -- the input that used to crash the copy", beta.Dates is None or beta.Dates.IsEmpty())
Click(main, "Beta")
destroys["n"]=0
main.OnPopupChangeConSeries(None)

Check("no crash on the blank date; the move ran", "/SeriesB/Beta/index.html" in FakeFTP.files)
Check("Beta's files were copied into SeriesB (page + pdf)", "/SeriesB/Beta/index.html" in FakeFTP.files and "/SeriesB/Beta/doc.pdf" in FakeFTP.files)
Check("the old /SeriesA/Beta directory was deleted", not any(k.startswith("/SeriesA/Beta/") for k in FakeFTP.files))
Check("SeriesA no longer lists Beta", not any(r.Name == "Beta" for r in main.Datasource.Rows))
Check("the new SeriesB row links to the local index.html (a normal local entry)",
      "<title>Beta</title>" in FakeFTP.files.get("/SeriesB/Beta/index.html", ""))
sB=CS.ConSeriesFrame("", "SeriesB", ["SeriesA", "SeriesB"], show=False)
Check("reopening SeriesB shows Beta inserted in alphabetical order before Mu, linked locally",
      [r.Name for r in sB.Datasource.Rows] == ["Beta", "Mu"] and
      next(r for r in sB.Datasource.Rows if r.Name == "Beta").URL == "index.html")
_origDestroy(sB)
Check("the moved page's nav was regenerated: its next button points at Mu",
      "conpubs/SeriesB/Mu/index.html" in FakeFTP.files.get("/SeriesB/Beta/index.html", ""))
Check("old-series gap stitched: Alpha's next now points at Gamma (Beta is gone)",
      "conpubs/SeriesA/Gamma/index.html" in FakeFTP.files.get("/SeriesA/Alpha/index.html", "") and
      "Beta" not in FakeFTP.files.get("/SeriesA/Alpha/index.html", ""))
Check("the hidden helper ConSeriesFrame was destroyed exactly once (no leak)", destroys["n"] == 1)

# ================= 2: move-and-link, renaming to a name WITH A SPACE (tests URL escaping) =================
FakeFTP.files=dict(SEED); FakeFTP.dirs=set(); FakeFTP.cwd="/"; FakeFTP.failPutOf=""
boxes.clear(); yesno["v"]=wx.ID_YES; pick["v"]="SeriesB"
inputs["v"]=["Gamma Two", "Gamma"]     # new name in SeriesB; retained-link name in SeriesA
main=OpenSeriesA()
Click(main, "Gamma")
main.OnPopupChangeConSeries(None)

Check("move-and-link: files copied to the space-named new dir in SeriesB",
      "/SeriesB/Gamma Two/index.html" in FakeFTP.files and "/SeriesB/Gamma Two/doc.pdf" in FakeFTP.files)
Check("move-and-link: the old /SeriesA/Gamma directory was deleted (orphaned)",
      not any(k.startswith("/SeriesA/Gamma/") for k in FakeFTP.files))
glink=next((r for r in main.Datasource.Rows if r.Name == "Gamma"), None)
Check("the retained SeriesA row is now a cross-link", glink is not None and glink.IsCrossLink)
Check("the cross-link URL is percent-escaped (space -> %20), not raw",
      glink is not None and glink.URL == "../SeriesB/Gamma%20Two/index.html")
Check("the cross-link's SpecialText is the target con's new name", glink is not None and glink.SpecialText == "Gamma Two")
Check("SeriesA still lists Gamma (as the cross-link) -- not deleted", any(r.Name == "Gamma" for r in main.Datasource.Rows))

# ================= 3: a con WITH a sub-page is refused (not half-moved) =================
FakeFTP.files=dict(SEED); FakeFTP.dirs=set(); FakeFTP.cwd="/"; FakeFTP.failPutOf=""
boxes.clear(); yesno["v"]=wx.ID_NO; pick["v"]="SeriesB"; inputs["v"]=[]
before=dict(FakeFTP.files)
main=OpenSeriesA()
Click(main, "SubCon")
main.OnPopupChangeConSeries(None)
Check("sub-page con: the move is refused and the user is told", any("has sub-pages" in b for b in boxes))
Check("sub-page con: nothing on the server changed, SubCon stays in SeriesA",
      FakeFTP.files == before and any(r.Name == "SubCon" for r in main.Datasource.Rows))

# ================= 4: new-series save fails -> old series left untouched =================
FakeFTP.files=dict(SEED); FakeFTP.dirs=set(); FakeFTP.cwd="/"
boxes.clear(); yesno["v"]=wx.ID_NO; pick["v"]="SeriesB"; inputs["v"]=[]
FakeFTP.failPutOf="/SeriesB/index.html"      # only the SeriesB series-index upload fails
main=OpenSeriesA()
Click(main, "Alpha")
main.OnPopupChangeConSeries(None)
Check("new-series save fails: the user is told the move did not complete", any("could not be saved" in b for b in boxes))
Check("new-series save fails: SeriesA still lists Alpha and its directory is intact (nothing lost)",
      any(r.Name == "Alpha" for r in main.Datasource.Rows) and "/SeriesA/Alpha/index.html" in FakeFTP.files)

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
