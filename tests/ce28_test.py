# CE-28: Unlink / Delete no longer touch the server at once; the neighbours are stitched when the series page is uploaded.
from cefake import *

for action in ("unlink", "delete"):
    s=BuildSeries([("A", True), ("Mid", True), ("B", True)])
    before=(Nav("A"), Nav("B"), FakeFTP.files["/S/index.html"])
    s._grid.clickedRow=1
    (s.OnPopupUnlink if action == "unlink" else s.OnPopupDeleteConPage)(None)
    Check(f"{action}: no server change before the series upload", (Nav("A"), Nav("B"), FakeFTP.files["/S/index.html"]) == before)
    Check(f"{action}: series marked as needing saving", s.NeedsSaving())
    assert s.UploadConSeries()
    Check(f"{action}: after series upload A's next is B", Points("A", "B") and not Points("A", "Mid"))
    Check(f"{action}: after series upload B's prev is A", Points("B", "A") and not Points("B", "Mid"))
    Check(f"{action}: pending list cleared", s._navPending == set())

# Closing without uploading: nothing touches the server (the frame and its pending list are just discarded).
s=BuildSeries([("A", True), ("Mid", True), ("B", True)])
before=dict(FakeFTP.files)
s._grid.clickedRow=1
s.OnPopupUnlink(None)
Check("unlink then discard: server untouched", FakeFTP.files == before)

# Stitch uses the list as it stands at upload time: unlink Mid, then also delete B -> A becomes last.
s=BuildSeries([("A", True), ("Mid", True), ("B", True), ("C", True)])
s._grid.clickedRow=1
s.OnPopupUnlink(None)            # pending: A, B
s._grid.clickedRow=2
s.OnPopupDeleteConPage(None)     # deletes B; pending adds C (prev of B is A, already pending)
assert s.UploadConSeries()
Check("combined: A's next is C", Points("A", "C"))
Check("combined: C's prev is A", Points("C", "A"))
Check("combined: deleted B's page untouched (not regenerated)", Points("B", "Mid"))

# Deleting only an unlinked row queues nothing.
s=BuildSeries([("A", True), ("U", False), ("B", True)])
s._grid.clickedRow=1
s.OnPopupDeleteConPage(None)
Check("deleting an unlinked row queues nothing", s._navPending == set())

Done()
