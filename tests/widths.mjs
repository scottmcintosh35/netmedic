// Shared by the browser tests: the first column of a list is dragged, rows get compact, both are kept, and everything can be reset.
export async function widths(p, must, hash) {
  const width = () => p.js('return $("#main thead th").getBoundingClientRect().width'), ready = () => p.until('$("#main thead .colgrip") && $("#main tbody tr")', "the list " + hash);
  const mouse = (type, x, y, held) => p.cmd("Input.dispatchMouseEvent", {type, x, y, button: type === "mouseMoved" && !held ? "none" : "left", buttons: held ? 1 : 0, clickCount: type === "mouseMoved" ? 0 : 1});
  await p.go(hash); await ready();
  const was = await width(), at = await p.js('const e = $("#main thead .colgrip"); e.scrollIntoView({block: "center"}); await wait(60); const r = e.getBoundingClientRect(); return {x: r.left + r.width / 2, y: r.top + r.height / 2}');
  await mouse("mouseMoved", at.x, at.y); await mouse("mousePressed", at.x, at.y); for (let i = 1; i <= 6; i++) await mouse("mouseMoved", at.x + 10 * i, at.y, true); await mouse("mouseReleased", at.x + 60, at.y);
  const now = await width(); must(Math.abs(now - was - 60) <= 3, `${hash}: ${now} wide instead of ${was + 60}`);
  await p.click("summary", "Columns"); await p.click(".compactrows"); await p.until('$("#main table.tight")', "compact rows"); must(await p.js('return $$("#main tbody tr").every(r => r.offsetHeight < 60)'), hash + ": a compact row is too high"); await p.shot("widths-" + hash.replace("/", "-"));
  await p.go("devices"); await p.until('location.hash.startsWith("#/devices")', "another page"); await p.go(hash); await ready(); must(Math.abs(await width() - now) <= 1 && await p.js('return !!$("#main table.tight")'), hash + ": the widths or the compact rows were forgotten");
  await p.click("summary", "Columns"); await p.click(".compactrows"); await p.click("#main button", "Reset the widths"); await p.until('!$("#main table.sized") && !$("#main table.tight")', "the usual list");
}
