# CE-6: renaming a con instance (OnPopupRenameConInstancePage / RenameConInstancePage).
# In-memory fake server; nothing touches fanac.org, no window shown.
# Exercised: a successful rename (folder moved, row name updated, neighbours regenerated EXACTLY ONCE),
# cwd-safety (rename works even when the FTP connection is sitting in another directory),
# and a failed rename (returns False, user told, nothing changed).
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
        FakeFTP.files[Norm(self._Abs(directory if directory else "/")+"/"+fname)]=s
        return True
    def BackupServerFile(self, pathname): return True
    def MKD(self, p):
        FakeFTP.dirs.add(self._Abs(p)); return True
    def Nlst(self, directory):
        p=self._Abs(directory)
        if not self._IsDir(p): return []
        names=set()
        for k in FakeFTP.files:
            if k.startswith(p+"/"):
                names.add(k[len(p)+1:].split("/")[0])
        return sorted(names)
    def CopyFile(self, oldpath, newpath, filename, Create=False):
        o=self._Abs(oldpath)+"/"+filename; n=self._Abs(newpath)+"/"+filename
        if o not in FakeFTP.files: return False
        FakeFTP.files[n]=FakeFTP.files[o]; return True
    def DeleteDir(self, dirname):
        p=self._Abs(dirname)
        for k in [k for k in FakeFTP.files if k == p or k.startswith(p+"/")]:
            del FakeFTP.files[k]
        FakeFTP.dirs.discard(p); return True
    # Rename operates RELATIVE TO THE CURRENT DIRECTORY, like the real FTP.Rename.
    def Rename(self, oldname, newname):
        o=self._Abs(oldname); n=self._Abs(newname)
        if not self.FileExists(oldname):          # old must exist in the cwd (mirrors FTP.Rename)
            return False
        moved=False
        for k in [k for k in FakeFTP.files if k == o or k.startswith(o+"/")]:
            FakeFTP.files[n+k[len(o):]]=FakeFTP.files.pop(k)
            moved=True
        return moved
    def AppendString(self, fname, s): return True
    def GetEditor(self): return "test"
    def LoggingOff(self): pass
    @property
    def LastMessage(self): return "(fake: rename failed)"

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

from ConSeries import Con

boxes=[]
wx.MessageBox=lambda *a, **k: (boxes.append(a[0] if a else ""), wx.OK)[1]

rename_input={"v": ""}
CS.wxMessageDialogInput=lambda *a, **k: rename_input["v"]

# Count the neighbour-regeneration calls to prove it happens exactly once per rename (was twice).
_origRegen=CS.ConSeriesFrame.RegenerateAdjacentConInstancePages
regen={"n": 0}
def CountingRegen(self, *a, **k):
    regen["n"]+=1
    return _origRegen(self, *a, **k)
CS.ConSeriesFrame.RegenerateAdjacentConInstancePages=CountingRegen

class Ev:
    def Skip(self): pass

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

# ---- build one series (Alpha, Beta, Gamma), each a folder with index.html + a pdf ----
def MakeConPage(series, con, pdf="doc.pdf"):
    ci=CI.ConInstance("/"+series, series, con)
    r=CI.ConInstanceRow(); r.DisplayTitle=pdf; r.SiteFilename=pdf; r.Size=0.2; r.Pages=1
    ci.ConInstanceRows=[r]
    assert ci.Upload(con), f"could not build {series}/{con}"
    FakeFTP.files["/"+series+"/"+con+"/"+pdf]="%PDF-"+con

def BuildWorld():
    FakeFTP.files={}; FakeFTP.dirs=set(); FakeFTP.cwd="/"
    s=CS.ConSeriesFrame("", "SeriesA", ["SeriesA"], show=False)
    s.Datasource.Rows=[Con(Name=n, URL="index.html") for n in ("Alpha", "Beta", "Gamma")]
    assert s.UploadConSeries(), "could not build SeriesA"
    _origRegen  # noqa
    for con in ("Alpha", "Beta", "Gamma"):
        MakeConPage("SeriesA", con)
    return dict(FakeFTP.files)

def OpenSeriesA():
    return CS.ConSeriesFrame("", "SeriesA", ["SeriesA"], show=False)

def Click(frame, name):
    frame._grid.clickedRow=next(i for i, r in enumerate(frame.Datasource.Rows) if r.Name == name)

SEED=BuildWorld()
print(f"(built SeriesA={[r.Name for r in OpenSeriesA().Datasource.Rows]})\n")

OLDNAV="conpubs/SeriesA/Beta/index.html"      # the old folder path; must not survive in neighbours

# ================= 1: a straightforward rename, Beta -> BetaX =================
FakeFTP.files=dict(SEED); FakeFTP.dirs=set(); FakeFTP.cwd="/"
boxes.clear(); regen["n"]=0; rename_input["v"]="BetaX"
main=OpenSeriesA()
Click(main, "Beta")
main.OnPopupRenameConInstancePage(Ev())

Check("the server folder was renamed: /SeriesA/Beta is gone", not any(k.startswith("/SeriesA/Beta/") for k in FakeFTP.files))
Check("the new folder exists with the page AND the pdf (whole dir moved)",
      "/SeriesA/BetaX/index.html" in FakeFTP.files and "/SeriesA/BetaX/doc.pdf" in FakeFTP.files)
Check("the row's Name was updated to the new name", any(r.Name == "BetaX" for r in main.Datasource.Rows) and not any(r.Name == "Beta" for r in main.Datasource.Rows))
Check("the neighbours were regenerated EXACTLY ONCE (was twice before the fix)", regen["n"] == 1)
Check("no error box was shown on success", boxes == [])
alpha=FakeFTP.files.get("/SeriesA/Alpha/index.html", "")
gamma=FakeFTP.files.get("/SeriesA/Gamma/index.html", "")
Check("prev-neighbour Alpha's next button now points at the NEW name", "conpubs/SeriesA/BetaX/index.html" in alpha)
Check("next-neighbour Gamma's prev button now points at the NEW name", "conpubs/SeriesA/BetaX/index.html" in gamma)
Check("no neighbour is left pointing at the OLD folder path", OLDNAV not in alpha and OLDNAV not in gamma)

# ================= 2: cwd-safety -- rename still works when the connection is in another directory =================
FakeFTP.files=dict(SEED); FakeFTP.dirs=set()
FakeFTP.cwd="/SeriesA/Gamma"       # deliberately NOT the series dir; the old code renamed relative to here and failed
boxes.clear(); regen["n"]=0; rename_input["v"]="BetaX"
main=OpenSeriesA()
Click(main, "Beta")
main.OnPopupRenameConInstancePage(Ev())
Check("cwd-safety: rename succeeded despite a wrong starting directory (SetDirectory applied)",
      "/SeriesA/BetaX/index.html" in FakeFTP.files and not any(k.startswith("/SeriesA/Beta/") for k in FakeFTP.files))
Check("cwd-safety: still no spurious error box", boxes == [])

# ================= 3: a failed rename leaves everything unchanged =================
FakeFTP.files=dict(SEED); FakeFTP.dirs=set(); FakeFTP.cwd="/"
FakeFTP.files={k: v for k, v in FakeFTP.files.items() if not k.startswith("/SeriesA/Beta/")}  # server folder vanished
before=dict(FakeFTP.files)
boxes.clear(); regen["n"]=0; rename_input["v"]="BetaX"
main=OpenSeriesA()
Click(main, "Beta")
main.OnPopupRenameConInstancePage(Ev())
Check("failed rename: the user is told nothing was changed", any("Could not rename" in b for b in boxes))
Check("failed rename: the row keeps its old name", any(r.Name == "Beta" for r in main.Datasource.Rows) and not any(r.Name == "BetaX" for r in main.Datasource.Rows))
Check("failed rename: no new folder was created", not any(k.startswith("/SeriesA/BetaX/") for k in FakeFTP.files))
Check("failed rename: neighbours were NOT regenerated", regen["n"] == 0)
Check("failed rename: the rest of the server is untouched", FakeFTP.files == before)

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
