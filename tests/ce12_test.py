# CE-12: the main page's top commentary (<fanac-stuff>) must now be loaded on download, so it persists across
# an upload instead of being wiped by the empty text box. In-memory fake server; no network, no window shown.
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
        if d is None or d == "": return True
        FakeFTP.cwd=self._Abs(d); return True
    def CWD(self, d): return self.SetDirectory(d)
    def FileExists(self, p): return self._Abs(p) in FakeFTP.files
    def PathExists(self, p): return self.FileExists(p)
    def GetFileAsString(self, directory, fname, TestLoad=False):
        self.SetDirectory(directory)
        return FakeFTP.files.get(self._Abs(fname))
    def PutFileAsString(self, directory, fname, s, create=False):
        FakeFTP.files[Norm(self._Abs(directory if directory else "/")+"/"+fname)]=s
        return True
    def BackupServerFile(self, pathname): return True
    def AppendString(self, fname, s): return True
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

from HelpersPackage import FindBracketedText2

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

TOP="Welcome to the <b>conpubs</b> list &amp; archive.\nA second line of commentary."
def MainPage(topcontent):
    return ("<html><body>\n"
            f"<fanac-stuff>{topcontent}</fanac-stuff>\n"
            "<fanac-table><ul>\n"
            '<li><a href="./xxxTest/index.html">xxxTest</a></li>\n'
            '<li><a href="./Boskone/index.html">Boskone</a></li>\n'
            "</ul></fanac-table>\n</body></html>")

# ---- 1: download loads the top text into the box (the fix) ----
FakeFTP.files={"/index.html": MainPage(TOP)}; FakeFTP.cwd="/"
main=CE.ConEditorFrame(None)
Check("download loads <fanac-stuff> into the top-text box (was empty before)", main.m_textCtrlTopText.GetValue() == TOP)
Check("the series list still loaded normally alongside it", [r.Name for r in main.Datasource.Rows] == ["xxxTest", "Boskone"])
Check("a freshly loaded page is not marked as needing saving", not main.NeedsSaving())

# ---- 2: upload now preserves the top text (persists) instead of wiping it ----
main.UploadMainConlist()
up=FakeFTP.files["/index.html"]
got, _=FindBracketedText2(up, "fanac-stuff", caseInsensitive=True)
Check("after upload the page still carries the same top text", got == TOP)

# ---- 3: full round-trip is stable (download the uploaded page -> same text again) ----
main2=CE.ConEditorFrame(None)
Check("reopening the uploaded page shows the same top text (round-trip stable)", main2.m_textCtrlTopText.GetValue() == TOP)
main2.UploadMainConlist()
got2, _=FindBracketedText2(FakeFTP.files["/index.html"], "fanac-stuff", caseInsensitive=True)
Check("a second upload keeps it byte-identical (idempotent)", got2 == TOP)

# ---- 4: a page with an empty <fanac-stuff> still works (no crash, stays empty) ----
FakeFTP.files={"/index.html": MainPage("")}; FakeFTP.cwd="/"
m3=CE.ConEditorFrame(None)
Check("empty top text loads as empty, no crash", m3.m_textCtrlTopText.GetValue() == "")
m3.UploadMainConlist()
got3, _=FindBracketedText2(FakeFTP.files["/index.html"], "fanac-stuff", caseInsensitive=True)
Check("empty top text round-trips as empty", got3 == "")

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
