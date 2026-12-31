import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
const src = readFileSync(new URL("../netmedic/webui/wazuhrows.js", import.meta.url));
const {matches, problems, vulnerabilities} = await import("data:text/javascript;base64," + src.toString("base64"));
const a = {agent:"1", name:"Example", id:1, events:["257"], rollup:"same", count:1597, level:9, first:10, last:12};
const b = {...a, id:2, count:151, level:10, first:8, last:11, ack:"tech"};
const groups = problems([a,b,{...a,agent:"2"},{...a,quiet:true}]);
assert.equal(groups.length,3);
const g = groups[0];
assert.deepEqual([g.count,g.level,g.first,g.last,g.children[1].ack],[1748,10,8,12,"tech"]);
assert.equal(matches({...a,provider:"SRMSVC"},"2","rms"),false);
assert.equal(matches({...a,advice:"SRMSVC"},"","rms"),false);
const v = {cve:"CVE-2024-1234",hosts:{"1":"A","2":"B"},severity:"High",
  details:[{agent:"1",package:"Product"},{agent:"2",package:"Product"}]};
assert.equal(vulnerabilities([v],"agent","","","").length,2);
assert.equal(vulnerabilities([v],"software","","","urgent")[0].hosts.size,2);
assert.equal(vulnerabilities([v],"cve","1","","")[0].details.length,1);
assert.equal(vulnerabilities([v],"cve","","","Low").length,0);
assert.equal(vulnerabilities([{...v,details:undefined}],"agent","","","").length,2);
