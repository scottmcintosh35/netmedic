// The print button of a report that was opened from the server.
const place = document.getElementById("print"), button = document.createElement("button");
button.textContent = "Print or save as PDF";
button.addEventListener("click", () => print());
place.append(button);
if (new URLSearchParams(location.search).get("print") === "1") addEventListener("load", () => setTimeout(() => print(), 200));
