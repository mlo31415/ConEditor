# A Site Name with a leading/trailing space must not reach the page's href: the FTP server drops the
# leading space when it stores the file, so "%20Name.pdf" links 404 (Interaction "Interaction Flyer 2").
# Also: an old page already carrying such an href is repaired by a download/upload cycle.
# In-memory fake server; no network.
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
import ConInstance as CI
CI.FTP=FakeFTP
wx.MessageBox=lambda *a, **k: wx.OK

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

PAGE="/Worldcon/Interaction/index.html"

# ---- 1: the setter strips ----
r=CI.ConInstanceRow(); r.SiteFilename=" Interaction Flyer 2.pdf "
Check("SiteFilename setter strips leading/trailing spaces", r.SiteFilename == "Interaction Flyer 2.pdf")

# ---- 2: an uploaded page has no %20 at the start of the href ----
FakeFTP.files={}; FakeFTP.cwd="/"
ci=CI.ConInstance("/Worldcon", "Worldcon", "Interaction")
r=CI.ConInstanceRow(); r.DisplayTitle="Interaction Flyer 2"; r.SiteFilename=" Interaction Flyer 2.pdf"; r.Pages=2; r.Size=1.1
ci.ConInstanceRows=[r]
assert ci.Upload("Interaction"), "could not build the page"
page=FakeFTP.files[PAGE]
Check("uploaded href has no leading %20", 'href="Interaction%20Flyer%202.pdf' in page and 'href="%20' not in page)

# ---- 3: an old page with a %20-prefixed href is repaired by download + upload ----
FakeFTP.files[PAGE]=page.replace('href="Interaction%20Flyer', 'href="%20Interaction%20Flyer')
assert 'href="%20' in FakeFTP.files[PAGE], "could not simulate the old page"
ci2=CI.ConInstance("/Worldcon", "Worldcon", "Interaction")
assert ci2.Download(), "could not download the page"
rows=[x for x in ci2.ConInstanceRows if not x.IsTextRow and not x.IsLinkRow and not x.IsSubPageRow]
Check("download of the old page yields a stripped Site Name", len(rows) == 1 and rows[0].SiteFilename == "Interaction Flyer 2.pdf")
assert ci2.Upload("Interaction")
Check("re-upload writes the corrected href", 'href="%20' not in FakeFTP.files[PAGE] and 'href="Interaction%20Flyer%202.pdf' in FakeFTP.files[PAGE])

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
