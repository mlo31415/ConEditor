# CE-30: the con-instance name box is read-only, so it can no longer diverge from the con's folder name.
from cefake import *

Reset()
d=CF.ConInstanceDialogClass("/S", "S", "Con", "", "", Create=True)
Check("con: the con-name box is read-only", not d.tConInstanceName.IsEditable())
Check("con: the Fancy URL box is still read-only", not d.tConInstanceFancyURL.IsEditable())
d.ConInstanceName="Con"
Check("con: the name can still be set programmatically", d.ConInstanceName == "Con")
Check("con: the credits box is still editable", d.tCredits.IsEditable())
Check("con: the top text is still editable", d.topText.IsEditable())
d.Destroy()

Done()
