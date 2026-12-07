# A row whose link names a folder that differs from its Display Name -- e.g. on the Swancon page
# <a href="Swancon 2002/index.html">Swancon 2002: Dragons of the World</a> -- is handled by its folder everywhere
# CE touches the server: open, upload, prev/next, regenerate, rename, survey.
from cefake import *

# ---------------- Con.IsLocalPage / Con.Folder ----------------
def C(name, url): return Con(Name=name, URL=url)
Check("differing folder link is a local page", C("X: Y", "X/index.html").IsLocalPage)
Check("differing folder link -> Folder is the link's folder", C("X: Y", "X/index.html").Folder == "X")
Check("standard link -> Folder is the Display Name", C("Alpha", "index.html").Folder == "Alpha" and C("Alpha", "index.html").IsLocalPage)
Check("unlinked -> not local, Folder is the Display Name", not C("Alpha", "").IsLocalPage and C("Alpha", "").Folder == "Alpha")
Check("cross-link -> not local", not C("Alpha", "../T/Alpha/index.html").IsLocalPage)
Check("external link -> not local", not C("Alpha", "https://example.com/x/index.html").IsLocalPage)
Check("other page link -> not local", not C("Alpha", "alpha.html").IsLocalPage)
Check("%-encoded folder is decoded", C("Dir 2: Long", "Dir%202/index.html").Folder == "Dir 2")
Check("html-escaped folder is unescaped", C("A & B: Long", "A &amp; B/index.html").Folder == "A & B")

# ---------------- the series-page cell round-trips unchanged ----------------
cell='<a href="Swancon 2002/index.html">Swancon 2002: Dragons of the World</a>'
name, url, extra=CS.ConSeriesFrame.ConNameInfoUnpack(cell)
Check("unpack keeps the differing link", name == "Swancon 2002: Dragons of the World" and url == "Swancon 2002/index.html")
Check("pack writes the same cell back", CS.ConSeriesFrame.ConNameInfoPack(name, url, extra) == cell)

# ---------------- a series A, "Long: Name" (folder Dir), B ----------------
def Build():
    Reset()
    s=CS.ConSeriesFrame("", "S", ["S"], show=False)
    s.Datasource.Rows=[Con(Name="A", URL="index.html"), Con(Name="Long: Name", URL="Dir/index.html"), Con(Name="B", URL="index.html")]
    assert s.UploadConSeries()
    for folder, prev, nxt in (("A", "", "Dir"), ("Dir", "A", "B"), ("B", "Dir", "")):
        ci=CI.ConInstance("/S", "S", folder); ci.ConInstanceRows=[]
        ci.PrevConInstanceName=prev; ci.NextConInstanceName=nxt
        assert ci.Upload(folder)
    return s

def BreakNav(folder):       # point a page's prev/next at nothing, so a regeneration can be seen
    ci=CI.ConInstance("/S", "S", folder); assert ci.Download()
    ci.PrevConInstanceName=""; ci.NextConInstanceName=""
    assert ci.Upload(folder)

s=Build()
Check("neighbours see the con by its folder", s.GetPrevNext(0) == ("", "Dir") and s.GetPrevNext(2) == ("Dir", ""))

# Open it: the dialog gets the folder; after an upload the row keeps its link and name.
opened=[]
origInit=FakeDlg.__init__
def SpyInit(self, *a, **k):
    origInit(self, *a, **k); opened.append(self)
FakeDlg.__init__=SpyInit
dlgCtl["uploaded"]=True
s.EditConInstancePage(1)
FakeDlg.__init__=origInit
Check("open: the dialog is given the folder", opened and opened[-1]._args[2] == "Dir")
Check("open: the dialog shows the Display Name", opened and opened[-1].ConInstanceName == "Long: Name")
Check("open: prev/next are the neighbours' folders", opened and opened[-1]._args[3:] == ("A", "B"))
Check("upload: the row keeps its link and name", s.Datasource.Rows[1].URL == "Dir/index.html" and s.Datasource.Rows[1].Name == "Long: Name")
Check("upload: no page in a folder named after the Display Name", "/S/Long: Name/index.html" not in FakeFTP.files)
Check("upload: the siblings carry their folders", opened and ("A", "", "A") in opened[-1].SiblingCons and ("B", "", "B") in opened[-1].SiblingCons)

# Regenerate pages: the con is included and found by folder.
s=Build()
BreakNav("Dir")
Check("regenerate: nothing fails", s.RegenerateConPages() == [])
Check("regenerate: its page is rebuilt in its folder", Points("Dir", "A") and Points("Dir", "B"))

# Neighbour regeneration links to the folder.
s=Build()
BreakNav("A"); BreakNav("B")
s.RegenerateAdjacentConInstancePages(1)
Check("neighbours: A's next and B's prev link to the folder", Points("A", "Dir") and Points("B", "Dir"))

# Survey counts it.
s=Build()
sv=s.SurveyForRegeneration()
Check("survey: all three cons read", sv["cons"] == 3 and sv["unreadable"] == [])

# Rename renames the real folder, after which the link is standard.
s=Build()
Check("rename succeeds", s.RenameConInstancePage(1, "NewName"))
Check("rename: the server folder renamed is the link's folder", ("Dir", "NewName") in FakeFTP.renames)
Check("rename: the row now has the standard link", s.Datasource.Rows[1].URL == "index.html" and s.Datasource.Rows[1].Folder == "NewName")
Check("rename: neighbours link to the new folder", Points("A", "NewName") and Points("B", "NewName"))

Done()
