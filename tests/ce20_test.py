# CE-20: _DisplayTitleFromFilename must not let the [IVXL]+ con-number group eat the start of the next
# word, and must re.escape() the series/con names so special regex chars match literally (and don't crash).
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
CF.ProgressMessage2=FakePM
wx.MessageBox=lambda *a, **k: wx.OK

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

FakeFTP.files={}; FakeFTP.cwd="/"
d=CF.ConInstanceDialogClass("/S", "S", "ZZZ", "", "", Create=True)   # Conname "ZZZ" won't match the test names

def Title(fn, series, conname="ZZZ"):
    d.Conname=conname
    return d._DisplayTitleFromFilename(fn, series)

# ---- the headline bug: a roman-numeral-looking word start must not be eaten ----
Check("'Worldcon Video Program.pdf' -> 'Video Program.pdf' (not 'deo Program.pdf')",
      Title("Worldcon Video Program.pdf", "Worldcon") == "Video Program.pdf")
Check("'Worldcon IVideo.pdf' -> 'IVideo.pdf' (leading roman letters not eaten)",
      Title("Worldcon IVideo.pdf", "Worldcon") == "IVideo.pdf")

# ---- a real con number IS still stripped ----
Check("'2004 Worldcon 62 Souvenir Book.pdf' -> 'Souvenir Book.pdf'",
      Title("2004 Worldcon 62 Souvenir Book.pdf", "Worldcon") == "Souvenir Book.pdf")
Check("'2004 Worldcon XVII Program.pdf' -> 'Program.pdf' (roman number stripped)",
      Title("2004 Worldcon XVII Program.pdf", "Worldcon") == "Program.pdf")
Check("'Worldcon Program.pdf' (no number) -> 'Program.pdf'",
      Title("Worldcon Program.pdf", "Worldcon") == "Program.pdf")
Check("an apostrophe-number like \"Westercon '87 Flyer.pdf\" -> 'Flyer.pdf'",
      Title("Westercon '87 Flyer.pdf", "Westercon") == "Flyer.pdf")

# ---- re.escape: regex-special characters in the series name match literally (and don't crash) ----
Check("a series name with '+' is matched literally (would otherwise be a regex error)",
      Title("C++ Con Program.pdf", "C++ Con") == "Program.pdf")
Check("a series name with parens is matched literally",
      Title("Con(X) Program.pdf", "Con(X)") == "Program.pdf")

# ---- re.escape on the con-name (second) pass ----
Check("a con name with parens is escaped on the second-pass strip",
      Title("Boskone (1) Flyer.pdf", "NoSuchSeries", conname="Boskone (1)") == "Flyer.pdf")

# ---- a filename with no series/con prefix is returned unchanged ----
Check("a filename with no matching prefix is left alone",
      Title("Random Document.pdf", "Worldcon") == "Random Document.pdf")

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
