# CE-10: Con.__hash__ must include SpecialText and Notes, so an Extras-only edit counts as "unsaved".
# Pure signature logic (plus one end-to-end NeedsSaving check on a ConSeriesFrame). No network.
import os, sys, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wx
app=wx.App()
from ConSeries import Con, ConSeries

results=[]
def Check(label, cond):
    results.append(bool(cond)); print("PASS" if cond else "FAIL", label)

# ---- Con-level: the hash reacts to each Extras field ----
base=Con(Name="Alpha", Locale="Boston", GoHs="Jo Walton", URL="index.html")
h0=base.Signature()

c=Con(Name="Alpha", Locale="Boston", GoHs="Jo Walton", URL="index.html"); c.SpecialText="see also"
Check("changing SpecialText changes the Con signature", c.Signature() != h0)

c=Con(Name="Alpha", Locale="Boston", GoHs="Jo Walton", URL="index.html"); c.Notes="cancelled"
Check("changing Notes changes the Con signature", c.Signature() != h0)

c=Con(Name="Alpha", Locale="Boston", GoHs="Jo Walton", URL="index.html")
Check("an identical Con still hashes the same (no spurious dirtiness)", c.Signature() == h0)

# the fields that already worked must keep working
for fld, mut in [("Name", lambda x: setattr(x, "Name", "Beta")),
                 ("Locale", lambda x: setattr(x, "Locale", "NYC")),
                 ("GoHs", lambda x: setattr(x, "GoHs", "Someone")),
                 ("URL", lambda x: setattr(x, "URL", ""))]:
    c=Con(Name="Alpha", Locale="Boston", GoHs="Jo Walton", URL="index.html"); mut(c)
    Check(f"changing {fld} still changes the signature", c.Signature() != h0)

# ---- List-level: a row's Extras edit changes the whole-series signature ----
cl=ConSeries()
cl.Rows=[Con(Name="Alpha", URL="index.html"), Con(Name="Beta", URL="index.html")]
s0=cl.Signature()
cl.Rows[1].Notes="moved"
Check("editing one row's Notes changes the ConSeries signature", cl.Signature() != s0)

# ---- End to end: ConSeriesFrame.NeedsSaving() now fires on an Extras-only edit ----
def Norm(p):
    p=re.sub("/+", "/", "/"+p); return p if p == "/" else p.rstrip("/")
class FakeFTP:
    files={"/SeriesA/index.html": "<html><body><fanac-table><ul></ul></fanac-table></body></html>"}; cwd="/"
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
    def AppendString(self, f, s): return True
    def GetEditor(self): return "test"
    def LoggingOff(self): pass
    @property
    def LastMessage(self): return ""
import ConInstance as CI, ConInstanceDeltaTracker as CT, ConInstanceFrame as CF, ConSeriesFrame as CS
for mod in (CI, CT, CF, CS):
    mod.FTP=FakeFTP
# No real progress dialog or message box: the real ones (with ProgressMessage2's timed Delay) made this test fail now and then
class FakePM:
    def __init__(self, *a, **k): pass
    def Update(self, *a, **k): pass
    def Destroy(self): pass
CF.ProgressMessage2=FakePM; CS.ProgressMessage2=FakePM
wx.MessageBox=lambda *a, **k: wx.OK
f=CS.ConSeriesFrame("", "SeriesA", ["SeriesA"], show=False)
f.Datasource.Rows=[Con(Name="Alpha", URL="index.html")]
f.MarkAsSaved()
Check("baseline: a freshly saved series does not need saving", not f.NeedsSaving())
f.Datasource.Rows[0].SpecialText="(see Beta)"
Check("after an Extras-only edit the series now needs saving (the CE-10 bug)", f.NeedsSaving())

print("\nALL PASS" if all(results) else "\nSOME FAILED", f"({sum(results)} of {len(results)})")
