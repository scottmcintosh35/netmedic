"""Plain English for every finding, by code: what it means, what anybody can do about it, and when IT is needed.

The text must be true for the server that NetMedic runs on. It never claims anything about the reader's own computer.
"""

DEFAULT_WHEN = "Contact your IT department if the problem continues."
_TABLE = {}


def _e(code, title, meaning="", do=(), it=False, confidence="confirmed", when=DEFAULT_WHEN):
    _TABLE[code] = {"title": title, "meaning": meaning, "do": list(do), "it": it, "confidence": confidence, "when": when}


OTHERS = "Check whether other people or devices nearby have the same problem."
RUN_AGAIN = "Wait a few minutes and run the test again."
NOW = "Contact IT now and send them this result."

# --- cable, Wi-Fi and address
_e("LINK_NONE", "This server has no network connection", "The server that NetMedic runs on has no usable network card.", ["Ask IT to check the server's network card."], True, when=NOW)
_e("LINK_OK", "The network cable or Wi-Fi works", "The connection between this server and the network is in order.")
_e("LINK_OFF", "A network connection is switched off", "The network connection of this server has been turned off in its settings.", ["Ask IT to turn it on again."], True, when=NOW)
_e("LINK_NO_CARRIER", "The network cable has no connection", "The server sees no device at the other end of its network cable.",
   ["Check that the network cable is firmly plugged in at both ends.", "Check that the network switch has power.", "Try another cable or another port."], True)
_e("LINK_UNUSED", "A spare network connection is not in use", "Another connection of this server works, so this is normal.")
_e("LINK_HALF_DUPLEX", "The network cable connection runs in a very slow mode", "Two devices disagree about how to talk to each other, which makes everything slow.", ["Ask IT to check the speed setting of the server and the switch."], True)
_e("LINK_SLOW", "The network cable connection is slower than usual", "The cable connection was set up at a low speed. A damaged cable or an old switch is the usual reason.", ["Try another network cable.", "Ask IT to check the switch port."], True, "likely")
_e("LINK_ERRORS", "Data is being damaged on the network cable", "Some data arrives damaged and has to be sent again. This makes the network slow and unreliable.", ["Replace the network cable.", "Try another port on the switch."], True, "likely")
_e("LINK_ERRORS_NOW", "Data is being damaged on the network cable right now", "New errors appeared while this test was running, so the fault is happening now.", ["Replace the network cable.", "Try another port on the switch."], True)
_e("LINK_DROPS", "The server had to throw some data away", "The server received more than it could handle, or data it does not need.", ["Ask IT to look at the load of this server."], True, "possible")
_e("LINK_FLAPPING", "The network connection has been going up and down", "The cable connection was lost and restored many times since the server was started.", ["Check that the cable is firmly plugged in.", "Replace the network cable."], True, "likely")
_e("LINK_SHAPED", "Somebody is slowing this connection down on purpose", "A test setting that adds delay or loss is active on this server.", ["Ask IT whether this setting is still needed."], True)
_e("LINK_WIFI_WEAK", "The Wi-Fi signal is weak", "The server is too far from the Wi-Fi access point, or something is in the way.", ["Move the server or the access point closer.", "Use a network cable if possible."], False)
_e("LINK_BOND", "One of several network cables has failed", "The connection still works over the remaining cable, but there is no spare any more.", ["Ask IT to check the failed cable soon."], True)
_e("ADDR_OK", "The server has a network address")
_e("ADDR_IPV6_ONLY", "The server uses only the newer kind of network address", "This is unusual, but not a fault.")
_e("ADDR_DUPLICATE", "Two devices use the same network address", "Both get in each other's way, so connections fail at random.", ["Ask IT to give one of the two devices another address."], True, when=NOW)
_e("ADDR_DHCP_FAILED", "The network did not give this server an address", "Devices normally get their address from the network when they start. That did not work here.",
   ["Restart the router if you are allowed to.", OTHERS], True, "likely")
_e("ADDR_NONE", "This server has no network address", "Without an address the server cannot talk to any other device.", [OTHERS, "Ask IT to check the address settings of the server."], True, when=NOW)

# --- router and routing
_e("ROUTE_OK", "The server knows its way to other networks")
_e("ROUTE_NONE", "This server does not know its router", "Only devices on the same local network can be reached. Everything else, including the internet, cannot.", ["Restart the router if you are allowed to.", "Ask IT to check the server's network settings."], True)
_e("ROUTE_LOCAL_ONLY", "Only the local network can be reached", "No router is set. On an isolated network this is normal.")
_e("ROUTE_AMBIGUOUS", "The server has two equal ways out", "Which one is used can change at any time, so connections may work only sometimes.", ["Ask IT to give one of the two ways priority."], True, "likely")
_e("ROUTE_GATEWAY_OUTSIDE", "The router's address does not fit this network", "The network settings of this server contradict each other.", ["Ask IT to check the address, mask and gateway of this server."], True, when=NOW)
_e("ROUTE_OVERLAP", "Two networks of this server overlap", "Answers may leave through the wrong connection.", ["Ask IT to separate the two networks."], True, "possible")
_e("GATEWAY_OK", "The router answers quickly", "The connection from this server to the router is in order.")
_e("GATEWAY_NOT_NEEDED", "No router is needed here", "The connection leads straight to the other side.")
_e("GATEWAY_SILENT", "The router is there, but does not answer test messages", "Many routers are set up this way. It is not a fault.", confidence="confirmed")
_e("GATEWAY_LOSS", "Some data is lost on the way to the router", "The fault is inside your own network, not at your internet provider.",
   ["If Wi-Fi is involved, move closer or use a cable.", "Restart the router if you are allowed to.", OTHERS], True, "likely")
_e("GATEWAY_SLOW", "The router answers slowly", "The router or the Wi-Fi may be overloaded.", ["Check whether somebody is moving large amounts of data.", RUN_AGAIN], True, "possible")
_e("GATEWAY_DOWN", "The router does not answer", "The router is the door to all other networks. Until it answers, nothing beyond it can be reached.",
   ["Check that the router has power.", "Restart the router if you are allowed to and wait five minutes.", OTHERS], True, when=NOW)
_e("GATEWAY_DUPLICATE", "Several devices claim to be the router", "Traffic may go to the wrong device. This can be a mistake or an attack.", ["Do not enter passwords until this is solved.", "Tell IT immediately."], True, when=NOW)

# --- internet
_e("INTERNET_OK", "The internet can be reached")
_e("INTERNET_SLOW", "The internet connection answers slowly", "Data takes a long time to travel. Web pages and calls feel slow.", ["Pause large downloads and backups.", RUN_AGAIN], True, "likely")
_e("INTERNET_LOSS", "Some data is lost on the way to the internet", "Pages load slowly or stop, and calls break up.", ["Pause large downloads and backups.", "Restart the router if you are allowed to.", OTHERS], True, "likely")
_e("INTERNET_DOWN", "The internet cannot be reached", "The local network works up to the router, but nothing beyond it answers.",
   ["Restart the router if you are allowed to and wait five minutes.", "Look up whether your internet provider reports an outage, for example on your phone.", OTHERS], True)
_e("INTERNET_PING_BLOCKED", "Test messages are blocked, but connections work", "A firewall blocks a kind of test message. For most uses this does not matter.")
_e("INTERNET_WEB_BLOCKED", "Something blocks web connections", "The internet answers simple test messages, but no web connection opens.", ["Ask IT whether a firewall or proxy was changed."], True, "likely")
_e("INTERNET_JITTER", "The connection is uneven", "The delay changes a lot from one moment to the next. Calls and video suffer most.", ["Pause large downloads and backups.", "Use a cable instead of Wi-Fi if possible."], True, "likely")
_e("INTERNET_OFFLINE", "Internet tests are turned off", "NetMedic is set to test only the local network.")
_e("MTU_OK", "Large data packets get through")
_e("MTU_BLACK_HOLE", "Large data packets disappear on the way", "Small things work, but large pages, uploads or file transfers stop halfway.", ["Ask IT to check the packet size (MTU) on the router or VPN."], True)
_e("IPV6_OK", "The newer internet addressing (IPv6) works")
_e("IPV6_BROKEN", "The newer internet addressing (IPv6) is set up, but does not work", "Many connections first try this way and wait before they use the other one, so they start slowly.", ["Ask IT to repair or turn off IPv6 on this network."], True)
_e("PORTAL_NONE", "No sign-in page is in the way")
_e("PORTAL_FOUND", "The network wants you to sign in first", "Web requests are answered by somebody else, usually the sign-in page of a guest network or a proxy.", ["Open a web browser on this network and sign in or accept the terms."], False, "likely")
_e("PORTAL_UNKNOWN", "It could not be tested whether a sign-in page is in the way", "The test page did not answer.", [RUN_AGAIN], False, "unknown")

# --- name lookup
_e("DNS_OK", "Website names can be looked up")
_e("DNS_SLOW", "Looking up website names takes long", "Every new page has to wait for this, so browsing feels slow.", ["Restart the router if you are allowed to.", RUN_AGAIN], True, "likely")
_e("DNS_NONE_SET", "No name server is set", "The server does not know whom to ask for the address of a website.", ["Ask IT to enter a DNS server."], True, when=NOW)
_e("DNS_ONE_DEAD", "One of the name servers does not work", "Another one takes over, but lookups may wait for the broken one first.", ["Ask IT to repair or remove the broken DNS server."], True)
_e("DNS_FAILED", "The network cannot look up website addresses", "Names such as example.com cannot be translated into the addresses that computers need, so websites do not open even if the connection works.",
   ["Restart the router if you are allowed to.", OTHERS, "Try another website."], True, "likely")
_e("DNS_NO_ADDRESS", "The name server answers, but gives no address", "The name server works, but its answer for the test name contains no usable address.", ["Ask IT to check the DNS server or a DNS filter."], True, "likely")
_e("DNS_NOT_ALLOWED", "A name server is not on the approved list", "This server uses a DNS server that the administrator has not approved, so it was not tested.", ["Ask IT to check the list of approved DNS servers."], True)
_e("DNS_NAME_OK", "The name was found")
_e("DNS_NAME_IS_ADDRESS", "The destination is a number address, so no name lookup is needed")
_e("DNS_NAME_UNKNOWN", "This name does not exist", "The name servers work, but none of them knows this name.", ["Check the spelling of the address.", "If it is an internal company name, ask IT whether it works from this server's network."], False, "likely")
_e("DNS_NAME_FAILED", "The address of this name could not be found", "The name servers did not give a usable answer.", ["Check the spelling of the address.", "Try another website. If that fails too, name lookup itself is broken."], True, "likely")
_e("DNS_ANSWER", "What a single name server says")
_e("DNS_HOSTS_FILE", "This server uses its own entry for this name", "The address comes from a file on this server and not from the name server. If the entry is old, only this server goes to the wrong place.", ["Ask IT to check the hosts file of this server."], True, "possible")

# --- this server
_e("TCP_OK", "Connections of this server behave normally")
_e("TCP_TROUBLE", "This server had trouble with its connections", "The connection counters of the server show unusual values.", ["Ask IT to look at the technical details."], True, "possible")
_e("TCP_TABLE_FULL", "The server's connection table is nearly full", "When it is full, new connections fail.", ["Ask IT to raise the limit or find out who opens so many connections."], True)
_e("HOST_PROXY", "This server is set up to use a proxy")
_e("HOST_NOTE", "Additional information")
_e("HOST_BLOCKED", "NetMedic may not read the network settings of its own server", "The system on which NetMedic runs does not allow it, so its cable, its address and its router could not be looked at. This is not a fault of the network.",
   ["Ask IT to allow it if these parts matter; the administrator guide explains how."], False, "unknown")
_e("CLOCK_OK", "The clock is right")
_e("CLOCK_WRONG", "The clock of this server is wrong", "Secure websites and sign-ins can fail when the clock is wrong.", ["Ask IT to turn on automatic time."], True)
_e("CLOCK_OFF", "The clock of this server is a few seconds off", "Websites and sign-ins still work. Times in log files are inaccurate, and the difference can grow.", ["Ask IT to turn on automatic time."], False)
_e("CLOCK_UNKNOWN", "The clock could not be compared")

# --- websites
_e("WEB_OK", "The website answers normally")
_e("WEB_REDIRECT", "The website sends visitors to another address", "This is normal for many sites.")
_e("WEB_REDIRECT_LOOP", "The website sends visitors around in circles", "The site keeps forwarding from one address to the next, so the page never opens.", ["Delete the cookies of this website and try again.", "Tell the owner of the website."], False, "likely")
_e("WEB_REDIRECT_UNTESTED", "The website forwards to an address that was not tested", "The next address is not one that may be tested from here.")
_e("WEB_SIGN_IN", "The website works and asks for a sign-in", "The connection is fine. The page is only shown after signing in.")
_e("WEB_DENIED", "The website refuses access", "The connection works, but the website does not allow this request. It may allow it from another place or after signing in.",
   ["Sign in to the website, if it has a sign-in.", "Ask the owner of the website whether you have permission."], False, "likely")
_e("WEB_NOT_FOUND", "The website works, but this page does not exist", "The connection is fine. The page may have been moved or the address may be mistyped.", ["Check the address for typing mistakes.", "Open the start page of the website and look for the page from there."], False)
_e("WEB_RATE_LIMIT", "The website asks to slow down", "The connection works, but the website received too many requests from this network.", ["Wait a few minutes and try again."], False)
_e("WEB_SERVER_ERROR", "The website has an internal error", "The connection works. The fault is in the website itself, not in your network.", [RUN_AGAIN, "Tell the owner of the website."], False)
_e("WEB_UNAVAILABLE", "The website is temporarily not available", "The connection works, but the website is overloaded, being repaired or partly down.", [RUN_AGAIN, "Tell the owner of the website if it lasts."], False)
_e("WEB_REJECTED", "The website did not accept the request", "The connection works, but the website does not understand or allow this request.", ["Check the address for typing mistakes."], False, "likely")
_e("WEB_UNEXPECTED", "The website gave an unusual answer", "The connection works, but the answer is not what this service should give.", ["Ask the person who looks after this service."], True, "likely")
_e("WEB_EXPECTED", "The service answers as expected")
_e("WEB_NOT_HTTP", "What answers there is not a working website", "A connection opens, but the answer is not a web page.", ["Check the address for typing mistakes.", "Tell the owner of the website."], True, "likely")
_e("WEB_REFUSED", "The website refuses the connection", "The server is there, but its website is not running.", [RUN_AGAIN, "Tell the owner of the website."], True, "likely")
_e("WEB_TIMEOUT", "The website does not answer in time", "NetMedic waited, but no answer came. The website may be overloaded, or something on the way drops the data.", [RUN_AGAIN, "Tell the owner of the website."], True, "possible")
_e("WEB_NO_CONNECTION", "The website could not be reached", "No connection was possible.", [RUN_AGAIN, "Try another website."], True, "possible")
_e("WEB_SLOW", "The website answers slowly", "The connection works, but the website takes long to answer.", [RUN_AGAIN, "Tell the owner of the website if it lasts."], False, "likely")
_e("WEB_TEST_FAILED", "Secure websites do not open", "The internet is there, but the test website could not be opened securely.", ["Check the date and time of the server.", "Ask IT whether a firewall or security product was changed."], True, "possible")
_e("WEB_SKIPPED", "Websites were not tested")
_e("TLS_OK", "The website's certificate is valid")
_e("TLS_EXPIRED", "The website's certificate has expired", "Browsers show a warning because the proof of the website's identity is out of date.", ["Do not enter passwords on this website for now.", "Tell the owner of the website."], True)
_e("TLS_EXPIRES_SOON", "The website's certificate expires soon", "It still works today, but browsers will show a warning when it is not renewed.", ["Tell the owner of the website."], True)
_e("TLS_UNTRUSTED", "The website's certificate is not trusted", "It cannot be proven that this is the real website. This is common for internal systems, but dangerous on the internet.",
   ["Do not enter passwords unless IT says that this is expected."], True, "confirmed")
_e("TLS_HANDSHAKE", "No secure connection could be set up", "Something answers, but both sides do not agree on a secure connection.", ["Check the address for typing mistakes.", "Tell the owner of the website."], True, "likely")
_e("TLS_OLD", "The website allows outdated security", "It works, but it is less safe than it should be.", ["Tell the owner of the website."], True)

# --- any destination
_e("TARGET_ROUTE", "A way to the destination exists")
_e("TARGET_NO_ROUTE", "There is no way to this destination", "The server has no connection to the network in which the destination is.", ["Run the test \"My Internet Is Not Working\"."], True, "likely")
_e("TARGET_OK", "The destination answers")
_e("TARGET_LOSS", "Some data to the destination is lost", "The connection works, but is unreliable.", [RUN_AGAIN], True, "likely")
_e("TARGET_NO_PING", "The destination does not answer test messages", "Many devices are set up this way, so this alone proves nothing.", confidence="unknown")
_e("TARGET_REJECTED", "A device on the way rejects the test messages", "Somebody on the way says that the destination cannot be reached.", ["Ask IT to check the path to the destination."], True, "possible")
_e("TARGET_ABSENT", "Nothing answers at this address", "On the local network no device uses this address at the moment.", ["Check that the device has power and is connected.", "Check that the address is right; it may have changed."], True, "likely")
_e("TARGET_DOWN", "The destination cannot be reached", "No answer came at all. The device may be off, or the way to it is interrupted.", ["Check that the device has power and is connected.", OTHERS, RUN_AGAIN], True, "possible")
_e("TARGET_TRACE", "Where the way to the destination ends")
_e("TARGET_ADDRESS", "Which address is tested")
_e("TARGET_ALL_OK", "Every address of this destination works")
_e("TARGET_PARTIAL", "Only some addresses of this destination work", "The name leads to several servers and not all of them answer. Depending on chance, it works for some people and not for others.",
   ["Try again; the next attempt may reach a working server.", "Tell the owner of the service."], True)
_e("PORT_OPEN", "The service accepts connections")
_e("PORT_CLOSED", "The device is there, but the service is not running", "The device answers, but nothing accepts connections for this service.", ["Restart the device or the service if you are allowed to.", "Check that the port number is right."], True, "likely")
_e("PORT_BLOCKED", "Something blocks the service", "The device is on, but the connection to this service gets no answer. Usually a firewall is the reason.", ["Ask IT whether a firewall blocks this service."], True, "likely")
_e("PORT_REJECTED", "A device on the way refuses the connection", "A router or firewall says that this connection is not allowed or not possible.", ["Ask IT to allow this connection."], True)
_e("PORT_UNKNOWN", "It cannot be told whether the service is running", "This kind of service (UDP) often gives no answer to a test, even when it works.", confidence="unknown")
_e("SERVICE_OK", "A saved service works")
_e("SERVICE_PRINTER_OK", "The printer accepts print jobs over the network")
_e("SERVICE_PRINTER_OFF", "The printer is on, but does not accept print jobs", "The device answers, but none of the usual printing services does.", ["Restart the printer.", "Check the printer's display for messages."], True, "likely")
_e("SERVICE_SHARE_OK", "The file server accepts connections")
_e("SERVICE_SHARE_OFF", "The server is on, but does not offer shared folders", "The server answers, but its file sharing service does not.", ["Check the name of the server for typing mistakes.", OTHERS], True, "likely")
_e("SERVICE_BEHIND_OK", "An internal system behind the VPN answers")
_e("SERVICE_BEHIND_DOWN", "An internal system behind the VPN cannot be reached", "The VPN server itself was tested separately. The way from this server to the internal system does not work.", ["Ask IT to check the VPN and the internal system."], True, "likely")
_e("SERVICE_SAVED_DOWN", "A saved service does not work", "One of the services that your administrator saved cannot be reached.", ["Open the test for this service to see more."], True, "confirmed")

# --- calls and stability
_e("VOICE_GOOD", "The connection is good enough for calls")
_e("VOICE_FAIR", "Calls may sometimes break up", "The connection is usable, but calls will not always be clear.", ["Use a cable instead of Wi-Fi if possible.", "Pause large downloads and backups during calls."], True, "likely")
_e("VOICE_POOR", "The connection is too poor for calls", "Too much data is lost or arrives too late, so voices break up.", ["Use a cable instead of Wi-Fi if possible.", "Pause large downloads and backups.", OTHERS], True, "likely")
_e("VOICE_UNKNOWN", "The call quality could not be measured", "The other side does not answer test messages, so nothing is known about calls.", ["Ask IT to test the phone system."], True, "unknown")
_e("VOICE_LOCAL", "The trouble begins inside your own network", "Already the way to the router is unreliable.", ["Use a cable instead of Wi-Fi if possible.", "Restart the router if you are allowed to."], True, "likely")
_e("STABLE_OK", "The connection was stable during the whole test")
_e("STABLE_SHORT", "Some single tests failed", "There were short gaps, but no real interruption.", ["Run a longer test."], False, "possible")
_e("STABLE_OUTAGE", "The connection was interrupted", "During the test the connection was lost at least once.", ["Note the times of the interruptions; they help IT to find the cause.", OTHERS, "Run a longer test."], True)
_e("STABLE_WHERE_LOCAL", "The interruptions begin inside your own network", "Already the router could not be reached at those moments, so the cable, the Wi-Fi, the switch or the router is the likely cause.", confidence="likely")
_e("STABLE_WHERE_BEYOND", "The interruptions begin beyond your router", "The router always answered, so the likely cause is the internet connection or your provider.", confidence="likely")
_e("STEP_SKIPPED", "Some later tests were skipped", "They need something that did not work before.", confidence="unknown")
_e("STEP_FAILED", "A test could not be run", "The test itself failed, so nothing is known about this part.", ["Run the test again."], True, "unknown")


def explain(code, severity="info", target=None):
    x = dict(_TABLE.get(code) or _TABLE["HOST_NOTE"])
    x["do"] = list(x["do"]) if severity in ("bad", "warn") else []
    if severity in ("bad", "warn") and not x["do"]:
        x["do"] = [RUN_AGAIN]
    return x


def codes():
    return dict(_TABLE)
