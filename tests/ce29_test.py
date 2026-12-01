# CE-29: RMB Rename on an unlinked row renames just the row (no server rename, no error); linked rows unchanged.
from cefake import *

class Evt:
    def Skip(self, *a): pass

# --- unlinked row ---
s=BuildSeries([("A", True), ("U", False), ("B", True)])
before=dict(FakeFTP.files)
msgboxes.clear()
CS.wxMessageDialogInput=lambda *a, **k: "U2"
s._grid.clickedRow=1
s.OnPopupRenameConInstancePage(Evt())
Check("unlinked: row renamed", s.Datasource.Rows[1].Name == "U2")
Check("unlinked: still unlinked", s.Datasource.Rows[1].URL == "")
Check("unlinked: no server rename attempted", FakeFTP.renames == [])
Check("unlinked: no error message", msgboxes == [])
Check("unlinked: server untouched", FakeFTP.files == before)
Check("unlinked: series needs saving", s.NeedsSaving())

# --- linked row still renames its folder on the server ---
s=BuildSeries([("A", True), ("Mid", True), ("B", True)])
CS.wxMessageDialogInput=lambda *a, **k: "Mid2"
s._grid.clickedRow=1
s.OnPopupRenameConInstancePage(Evt())
Check("linked: server folder renamed", FakeFTP.renames == [("Mid", "Mid2")] and "/S/Mid2/index.html" in FakeFTP.files)
Check("linked: row renamed", s.Datasource.Rows[1].Name == "Mid2")
Check("linked: neighbours point at the new name", Points("A", "Mid2") and Points("B", "Mid2"))

Done()
