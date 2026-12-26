# Quick start

NetMedic finds out why a network connection does not work, and explains it in plain English. It only looks: it never
changes a setting.

![The home page in Simple mode](simple.jpg)

## 1. Open it

Open the address that your IT department gave you, for example `http://SERVER:8787`, and sign in.

If there is a **Name** field and you got only a password, leave the name empty. If IT told you to use your Windows account, enter that name and password.
If there is a button such as **Sign in with Microsoft**, that is all you need.

NetMedic may ask you to choose a password of your own, or to connect an authenticator app on your phone. It leads you through it. Keep the recovery codes: they let you in if the phone is lost.

## 2. Choose your problem

| Choose | When |
|---|---|
| My Internet Is Not Working | Nothing opens. |
| My Internet Is Slow | Pages open, but take long. |
| I Cannot Access a Website | One website fails, others work. |
| I Cannot Connect to a Printer | Print jobs do not come out. |
| I Cannot Access a Shared Folder | A network drive or shared folder does not open. |
| My Connection Keeps Dropping | It works, stops, and works again. |
| My Phone Calls Are Breaking Up | Calls or video meetings stutter. |
| I Cannot Connect to My VPN | The VPN program cannot connect. |
| I Cannot Access an Application | One company program fails. |
| Run a Complete Health Check | You are not sure, or want to know whether all is well. |
| Create a Report for IT | Somebody asked you for details. |

Some tests ask what to test. Choose it from the list, or enter its address.

## 3. Wait for the result

You see each step while it runs. Most tests take less than half a minute. **Cancel Test** stops it. You may close the page:
the test goes on, and you find it under **Runs** (or **My tests**).

## 4. Read the answer

| Result | Meaning |
|---|---|
| Healthy | Everything that was tested works. |
| Attention Needed | It works, but something should be looked at. |
| Problem Detected | Something does not work. |
| Incomplete | A part could not be tested, so the answer may be missing something. |
| Stopped | Somebody canceled the test. |
| Unable to Run | The test could not start, for example because of a wrong address. |

Below it stand what is wrong, what it means, what you can do, and when to contact IT. The words after it tell how sure
the answer is: *Confirmed* was measured, *Likely* is the usual reason, *Possible* is one of several, *Unknown* means
that the tests do not tell.

## 5. Tell IT

**Copy for IT** copies a short summary for an email or a ticket. **Download Report** shows the whole report first, so that
you can read it before you share it. Private details are replaced, and passwords are never in it.

## 6. Was it down before?

**Monitoring** in the menu shows it, if your administrator turned it on. The first sentence says how the network is now. Below it,
each line is one part of the network: green is when it worked, red when it did not. Choose the period at the top, from the
last hour to the last 90 days, and press or point at a red piece to see when it began and how long it lasted.

![Monitoring: uptime, and a timeline of the interruptions](monitoring.jpg)

**Calendar** shows a whole month: green days were good, on yellow ones something was slow, on red ones something failed. Gray means that NetMedic did not watch
long enough to say. Choose a day to see what happened.

![The health calendar: one color for each day](calendar.jpg)

**Incidents** lists each outage with everything that it affected, and whether somebody already takes care of it.

**See what changed** compares the network with a time when everything worked, and says in plain words what is
different now.

## 7. The bell

The bell at the top shows what has happened since you last looked. Open an entry to read more; it is then marked as read, only for you.
If a warning says **estimate**, NetMedic calculated what may happen if things go on like this. It has not happened, and may not.

## 8. For technicians: devices, ports and tickets

If your administrator has connected them, the page of a **device** shows more than whether it is there: its entry in the inventory, its problems in Zabbix, and its tickets. For a switch, **Ports and health** draws its ports.
Green is connected, gray is free, amber is a warning, red is a fault, and a blue mark leads to the next switch. Press a port to see its traffic and what is connected.

![A switch: one square for each port](ports.jpg)

**Create a ticket** writes down what NetMedic has found. Read it, change what you like, then send it. If there is a ticket already, you see that one.

## Good to know

* **The tests run on the NetMedic server, not on your computer.** If the server is fine and your computer is not, the cause is
  probably near you: Wi-Fi, cable, or the computer itself.
* A word you do not know? Press the small **i** next to it, or open **Help**.
