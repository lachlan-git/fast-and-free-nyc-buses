const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const self={};
vm.runInNewContext(fs.readFileSync('docs/router.js','utf8'),{self});
const net={stops:[[-73.99,40.72],[-73.97,40.72]],routes:['b:B1'],
  edges:[[[1,0,600,510,120]],[]],walks:[[],[]]};
const before=self.BusRouter.route(net.stops[0],net.stops[1],net,false);
const after=self.BusRouter.route(net.stops[0],net.stops[1],net,true);
assert.equal(before.fare,3);
assert.equal(after.fare,0);
assert.equal(before.links,1);
assert.equal(after.links,1);
assert.ok(Math.abs(before.minutes-after.minutes-1.5)<1e-8);
assert.equal(self.BusRouter.route([0,0],net.stops[1],net,false),null);
// Cross-check an actual Brooklyn-to-Manhattan pin route against analysis.py.
const full=JSON.parse(fs.readFileSync('docs/network.json','utf8'));
const home=[-73.93757568534716,40.718119379753475];
const work=[-73.99253846350538,40.76244507581545];
for(const faster of [false,true]){
  const trip=self.BusRouter.route(home,work,full,faster);
  assert.equal(trip.fare,3);
  assert.ok(Math.abs(trip.minutes-40.1597925352421)<0.001);
}
console.log('Browser stop-link router tests passed');
