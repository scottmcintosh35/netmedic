# Branding

NetMedic can carry the name, the logo and the color of your organization. All of it is optional; without it, NetMedic looks as it was delivered.

**Settings → Branding**, with the permission **Change the name, logo and color of these pages**, which administrators have. A preview shows both themes side by side while you type. Nothing changes for others before you press **Save branding**.

![The branding settings with a preview of both themes](branding.jpg)

*The picture shows example data.*

## What can be set

| | Where it appears |
|---|---|
| Name of the organization | Signing in, reports, status page, wallboards |
| Name of this application | Instead of "NetMedic" in the menu, in the title of the tab and when signing in, for example "IT Network Center" |
| Main color | Buttons, links, marks, reports |
| Welcome text for signing in | Below the fields for name and password |
| Telephone, email, support portal, hours | **Contact IT support**, signing in, the status page, dashboards, and the end of a guided test |
| Line at the top of reports, text at the end of reports | Every report, on the page and in files |
| Logo and name on wallboards | Can be switched off, for example where visitors see the screen |

| Picture | |
|---|---|
| Logo | Used everywhere unless one of the next two is there. |
| Logo for the light theme, logo for the dark theme | For a logo that cannot be read on both. Reports use the light one, because paper is white. |
| Small picture in the browser tab | Square, 32 pixels or more. |

PNG, JPEG or GIF (the small one also ICO), at most 512 KB each. A transparent PNG, about 400 pixels wide, looks best. SVG is refused, because such a file can contain programs. WebP is refused, because reports and older browsers may not show it.

**The color stays readable.** Text in a pale yellow could not be read on white. NetMedic therefore makes the color darker for the light theme and lighter for the dark one, just as much as needed for a contrast of 4.5 to 1. The colors for states, such as red for a problem, never change.

**Reset everything** removes name, color and pictures.

## Good to know

* The page **About** and the reports always name NetMedic and its version, so that a mistake can be reported to the right place.
* Whoever can open the page for signing in sees the logo, the name, the welcome text and how to reach IT, also without an account. Write nothing there that strangers should not read.
* Name, texts and pictures are part of a [backup](administrator-guide.md#backup-and-restore). They are kept in `dash.db` in the data folder.
* NetMedic is delivered without the name of any organization, and sends none of this to anybody.
