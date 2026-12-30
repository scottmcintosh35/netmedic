"""What the tests about Cisco Meraki have in common: a complete NetMedic, a simulated Meraki, and short ways to ask for a page."""
from test_merakialerts import Alerts


class Case(Alerts):
    """Everything of the alerts, without its tests."""

    def setUp(self):
        super().setUp()
        self.g.alerts = []

    def save(self, **more):
        self.x.save(dict({k: v for k, v in self.x.set.items() if k != "key"}, **more))

    def health(self, **q):
        return self.call("", **q)["health"]

    def post(self, path, body):
        return self.call(path, body=body)

    def net(self, ref="N_1"):
        return next(r for r in self.call("/networks")["rows"] if r["netref"] == ref)

    def pair(self):
        return self.call("/appliances")["pairs"][0]


for name in [n for n in dir(Alerts) if n.startswith("test_")]:
    setattr(Case, name, None)


del Alerts
