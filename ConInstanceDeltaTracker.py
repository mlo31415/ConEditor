from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ConInstance import ConInstanceRow
from FTP import FTP

# These classes track changes to the list of files for a particular Con Instance
# All it cares about is the files and their names
# Once the user is done editing the ConInstance page and does an upload, this class will provide the instructions
#   for the upload so that all the accumulated edits get up there.

@dataclass
class Delta:
    Verb: str
    Con: ConInstanceRow
    Oldname: str=""
    Completed: bool=False       # Has this delta been successfully completed?

    def __str__(self) -> str:
        s=f"{self.Verb}: {self.Con}"
        if self.Oldname is not None and len(self.Oldname) > 0:
            s+=f" oldname={self.Oldname}"
        return s


# Changes (the tuple providing info needed to defined them) are (in the order in which they must be executed):
#       Delete a file which exists on the website ("delete", con, "")
#       Rename an existing website file ("rename", con, oldname)
#       Add a new file ("add", con, "")
#       Replace an existing file ("replace", con, oldname)
# When two deltas affect the same file, they are usually merged.  (E.g., Add followed by Delete cancels out; Add followed by Rename updates the Add with the new name.)
class ConInstanceDeltaTracker:
    def __init__(self) -> None:
        self._deltas: list[Delta]=list()

    def __str__(self) -> str:
        if self._deltas is None or len(self._deltas) == 0:
            return ""
        s=""
        for d in self._deltas:
            s+=f">>{d}\n"
        return s

    def Add(self, con: ConInstanceRow) -> None:
        self._deltas.append(Delta("add", con, ""))

    def Delete(self, con: ConInstanceRow) -> None:
        # The row object persists for the life of the row, so match pending changes by identity (matching by
        # DisplayTitle could cancel the wrong row's add when two rows share a title). A delete supersedes every
        # pending change for this row, so drop them all -- no point uploading (add/replace) or renaming a file we
        # are about to delete. But if a rename was pending, the server file is still at its ORIGINAL name, so
        # that (not the row's current, not-yet-applied name) is what the delete must target.
        pendingAdd=False
        renameOldname=""
        for item in self._deltas:
            if item.Con is con:
                if item.Verb == "add":
                    pendingAdd=True
                elif item.Verb == "rename" and renameOldname == "":
                    renameOldname=item.Oldname
        self._deltas=[d for d in self._deltas if d.Con is not con]
        # A row that was only ever a pending add is not on the website, so there is nothing to delete.
        if pendingAdd:
            return
        # Otherwise it is (or will be) on the website: queue a delete. Oldname carries the original server name
        # when a rename was pending, else "" (the executor then deletes the row's SiteFilename).
        self._deltas.append(Delta("delete", con, renameOldname))

    # Change the name of a file on the website site
    def Rename(self, con: ConInstanceRow, oldname: str) -> None:
        # Match by row identity (the same row object is reused for every edit). The renamed quantity is the
        # SiteFilename (server name), which lives on the row, so there is nothing to update on an existing delta.
        for i, item in enumerate(self._deltas):
            if item.Con is con:
                # A rename of a rename: the server file is still at the FIRST rename's Oldname, and the row
                # already carries the latest name, so the existing rename delta is correct as it stands. (The
                # old code rebuilt it with the intermediate name as Oldname, so the second rename then failed.)
                if item.Verb == "rename":
                    return
                # A rename of a newly-added file: the add will upload the row under its current name, so no
                # separate server rename is needed.
                if item.Verb == "add":
                    return
                # A rename over a pending replace: the replace deletes/uploads under the row's current name, so
                # the server file must be moved to that name FIRST. Insert the rename AHEAD of the replace
                # (appending it after would run the replace against a name the server does not have yet).
                if item.Verb == "replace":
                    self._deltas.insert(i, Delta("rename", con, oldname))
                    return

        # If it doesn't match anything in the delta list, then it must be a rename of an existing file.
        self._deltas.append(Delta("rename", con, oldname))

    # Drop every pending change for this row. Used when a row's file is abandoned (e.g. its link is replaced
    # with a foreign URL). Unlike Delete(), this never queues a server delete -- a file already on the website
    # is simply left there as an orphan.
    def Forget(self, con: ConInstanceRow) -> None:
        self._deltas=[d for d in self._deltas if d.Con is not con]

    # We want to replace one file with another
    def Replace(self, con: ConInstanceRow, oldname: str):
        # Match by row identity (the same row object is reused for every edit).
        for item in self._deltas:
            if item.Con is con:
                # The row is not on the server yet (pending add) or already pending a replace: the row now
                # carries the new local file, so the queued add/replace will upload it -- nothing more to do.
                if item.Verb in ("add", "replace"):
                    return
                # A replace over a pending rename: keep the rename (it moves the server file to the row's
                # current name first) and ALSO queue the replace so the new bytes are uploaded. The old code
                # overwrote the rename with another rename, so the new file was never uploaded.
                if item.Verb == "rename":
                    break

        # A new local file to replace an old one in an existing entry: delete the old file and upload the new.
        self._deltas.append(Delta("replace", con, oldname))


    @property
    def Num(self) -> int:
        return len(self._deltas)

    @property
    def Deltas(self) -> list[Delta]:
        return self._deltas


class UpdateFTPLog:
    g_ID: str|None =None
    g_Logfilename: str|None=None

    @staticmethod
    def Init(id: str, logfilename: str) -> None:
        UpdateFTPLog.g_ID=id
        UpdateFTPLog.g_Logfilename=logfilename

    @staticmethod
    def Tagstring() -> str:
        return f"[{FTP().GetEditor()}  {datetime.now().strftime('%A %B %d, %Y  %I:%M:%S %p')} EST]"


    @staticmethod
    def LogDelta(series: str, con: str = "", delta: Delta|None = None):
        lines=f"Uploaded ConInstance: {series}:{con}   {UpdateFTPLog.Tagstring()}\n"

        if delta is not None:
            lines+=f"^^delta by {FTP().GetEditor()}:\n>>{delta}\n"

        FTP().AppendString(UpdateFTPLog.g_Logfilename, lines)


    @staticmethod
    def LogText(txt: str):
        FTP().AppendString(UpdateFTPLog.g_Logfilename, f"{txt} {UpdateFTPLog.Tagstring()}\n")