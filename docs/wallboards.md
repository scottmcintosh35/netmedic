# Wallboards

A wallboard shows dashboards on a television or a large monitor, one after the other, without anybody being signed in there.

![A wallboard in the server room](wallboard.jpg)

*The picture shows example data.*

* [Set one up](#set-one-up)
* [Connect a screen](#connect-a-screen)
* [What it may show](#what-it-may-show)
* [At the screen](#at-the-screen)
* [When something is wrong](#when-something-is-wrong)
* [How it is protected](#how-it-is-protected)

## Set one up

**Dashboards → Wallboards → New wallboard.** This needs the permission **Set up wallboards and their screens**, which administrators have.

| Setting | Default | |
|---|---|---|
| Name | | For you; it is shown on the screen if there is no name of the organization. |
| Dashboards, in this order | | Templates, shared dashboards and your own, up to 20. What does not fit on the screen goes on a further page. |
| Seconds for each page | 30 | 5 to 3600. |
| Size of the text | Normal | It also follows the size of the screen. **Very large** is for a large room; there are then more pages with less on each. |
| Colors | Dark | Or light. |
| Red banner for | Critical infrastructure | Open incidents that nobody has acknowledged: of the network itself and of important devices, all of them, or none. |
| The banner can be acknowledged at the screen | on | That quiets this wallboard. The incident itself stays open. |
| Play a sound for new incidents, volume | off | Browsers ask for one click at the screen before they play sounds: **Allow the sound**. |
| Show date and time | on | In the time zone of the settings. |
| Locations | All | Or only some. |

A dashboard of your own that you choose here needs no sharing. If it changes, the screens follow by themselves. Name and logo of your organization come from [Branding](branding.md).

It fits screens from 1366×768 to 3840×2160 without scrolling. If a card has no room for all its entries, its head says how many are missing, for example **+2 more**; give the widget more height in the dashboard, or choose a smaller text.

## Connect a screen

1. Open the address of NetMedic with `/wall` at the end in the browser of the screen, for example `http://SERVER:8787/wall`. It shows a code.
2. In NetMedic, choose the wallboard, **Connect a screen**, and type the code. Give the screen a name, for example "Help desk, left".

The screen shows the wallboard at once, and again after it was switched off and on. The code works for 10 minutes and only once; then the screen shows a new one.

If somebody sits at that computer anyway, **Use this browser as a screen** does the same without a code. Sign out in the other tab afterwards if the screen is where others can reach it.

For a screen that starts by itself, open `/wall` in the kiosk mode of the browser, for example `chromium --kiosk http://SERVER:8787/wall`.

**Remove** disconnects a screen at once, for example when it is replaced or lost.

## What it may show

A wallboard is often where visitors can see it. States, incidents, availability and response times are always shown; the rest only if you allow it:

| Choice | |
|---|---|
| Devices, switches and their ports | Names, states, ports, temperatures and batteries. |
| Tickets and Zabbix problems | Their titles can hold names of people. |
| Addresses and technical details | IP addresses and exact messages. |

Names of people are never shown, except in titles of tickets. Widgets that need more than was allowed are left out. This also holds if the dashboard was made by an administrator.

## At the screen

Move the mouse, and buttons appear: back, stop, next, full screen. The arrow keys turn the pages, the space bar stops them, `f` switches to full screen.

Over `https://` the browser keeps the screen from turning itself off. Over `http://` browsers do not allow that; turn off the screen saver of that computer instead.

## When something is wrong

The top shows at every moment whether the screen is connected and when it was last updated:

| You see | Meaning |
|---|---|
| Connected | Everything is up to date. |
| Not up to date | NetMedic answers, but what it shows is old, for example because monitoring is off. A yellow line says why, and the values are gray. |
| No connection | NetMedic does not answer. The last values stay, gray and with their age, so that nobody mistakes them for the present. The screen tries again every few seconds and goes on by itself. |
| This screen was disconnected | Somebody has removed it. It shows a new code. |

## How it is protected

* The address holds no key and no password, so nobody can copy one from a photo of the screen.
* The screen has an identity of its own, in a cookie that scripts cannot read. It opens this one wallboard and nothing else: no settings, no tests, no other page.
* It can only read. The only exception is acknowledging the red banner, which you can turn off, and which concerns only the wallboard.
* NetMedic stores only a hash of the identity. Who connected which screen and when is in the access log.
* A backup has the screens only if it is encrypted and has the passwords.

Up to 30 wallboards and 60 screens. A screen that was not used for 400 days is forgotten.
