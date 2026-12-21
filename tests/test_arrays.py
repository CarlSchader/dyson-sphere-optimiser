import unittest
from collections import Counter, defaultdict
from math import hypot

from dsp.arrays import candidates
from dsp.catalog import MACHINES, RECIPES
from dsp.proliferation import Spray
from dsp.upgrades import Upgrades
from tests.test_spatial import decode


ALL = Upgrades(6, 3, 6)


def options(recipe, machine, *, station="ils", sorter=2014, **kwargs):
    return candidates(RECIPES[recipe], MACHINES[machine], MACHINES[2003], MACHINES[sorter],
                      station, upgrades=ALL, **kwargs)


def best(recipe, machine, *, stations=1, **kwargs):
    def score(c):
        e = c.estimate
        return e.capacity, -e.width * e.height, -sum(e.counts.values())
    return max((c for c in options(recipe, machine, **kwargs)
                if sum(c.estimate.counts.get(h, 0) for h in (2103, 2104)) <= stations), key=score)


class ArrayTests(unittest.TestCase):
    def test_twelve_real_ports_and_conserved_rates(self):
        for rid, mid, arms, target, ports in (
            (1, 2319, 6, 43200, {1001: 6, 1101: 6}),
            (51, 2318, 4, 14400, {1301: 4, 1302: 4, 1303: 4}),
            (65, 2319, 4, 28800, {1004: 8, 1106: 4}),  # repeated outer ore inputs
            (97, 2318, 3, 10800, {1101: 3, 1201: 3, 1202: 3, 1203: 3}),
            (9, 2902, 4, 28800, {1202: 4, 1301: 4, 6001: 4}),
        ):
            with self.subTest(recipe=rid):
                plan = best(rid, mid, warpers="auto")
                self.assertEqual((plan.arms, plan.estimate.capacity), (arms, target))
                self.check_decoded(plan, rid, mid, ports)

    def check_decoded(self, plan, rid, mid, expected_ports):
        recipe = RECIPES[rid]
        tile = plan.row()
        bs = decode(tile)
        self.assertEqual((tile.capacity, tile.counts, tile.width, tile.height),
                         (plan.estimate.capacity, plan.estimate.counts,
                          plan.estimate.width, plan.estimate.height))
        self.assertEqual(Counter(b.item for b in bs), tile.counts)
        self.assertEqual((tile.counts[2104], tile.counts[mid]), (1, plan.count))
        self.assertEqual(bs[0].params[328], 4)
        self.assertIn(1210, bs[0].params[:30:6])
        self.assertFalse(tile.ports)

        # Every path is a disjoint chain with either source or sink at hub 0.
        belts = {i for i, b in enumerate(bs) if b.item == 2003}
        self.assertEqual(len({(bs[i].x, bs[i].y) for i in belts}), len(belts))
        pred = Counter(bs[i].output for i in belts if bs[i].output in belts)
        self.assertTrue(all(n == 1 for n in pred.values()))
        used, lanes = {}, {}
        for first in belts - pred.keys():
            i = first
            while i in belts:
                self.assertNotIn(i, lanes)
                lanes[i] = first
                last, i = i, bs[i].output
                if i in belts:
                    self.assertTrue(.8 < hypot(bs[i].x - bs[last].x, bs[i].y - bs[last].y) < 1.1)
            demand = bs[first].input == 0
            self.assertEqual(i, -1 if demand else 0)
            edge = bs[first if demand else last]
            item = edge.params[0]
            self.assertIn(item, recipe.inputs if demand else recipe.outputs)
            port = edge.input_from_slot if demand else edge.output_to_slot
            self.assertNotIn(port, used)
            used[port] = item
            setting = 192 + 4 * port
            self.assertEqual(bs[0].params[setting], 1 if demand else 2)
            if demand:
                slot = bs[0].params[setting + 1]
                self.assertEqual(bs[0].params[(slot - 1) * 6], item)
        self.assertEqual(set(lanes), belts)
        self.assertEqual(set(used), set(range(12)))
        self.assertEqual(Counter(used.values()), expected_ports)

        # All these test fixtures can run every machine at nominal speed.
        # Charge that rate to the actual incident belts, not to a pooled cap.
        layers = Counter((b.x, b.y) for b in bs if b.item == mid)
        base_rate = MACHINES[mid].speed * 60 / recipe.seconds
        self.assertEqual(tile.capacity, sum(layers.values()) * base_rate)
        items, load = defaultdict(list), Counter()
        quantities = recipe.inputs | recipe.outputs
        for arm in (b for b in bs if b.item == 2014):
            demand = arm.input in belts
            j, k = (arm.output, arm.input) if demand else (arm.input, arm.output)
            machine = bs[j]
            self.assertEqual((machine.recipe, machine.z), (rid, 0))
            item = bs[lanes[k]].params[0] if demand else arm.filter_id
            items[j].append(item)
            load[lanes[k]] += quantities[item] * layers[machine.x, machine.y] * base_rate
        self.assertEqual(len(items), len(layers))
        for access in items.values():
            self.assertCountEqual(access, quantities.keys())
        self.assertEqual(len(load), 12)
        self.assertLessEqual(max(load.values()), 7200)

        poles = [p for p in bs if p.item == 2201]
        for b in bs:
            if b.item not in (2003, 2201):
                self.assertLessEqual(min(hypot(b.x - p.x, b.y - p.y) for p in poles), 8.34)
        connected, pending = poles[:1], poles[1:]
        while pending:
            reachable = [p for p in pending if any(hypot(p.x - q.x, p.y - q.y) <= 17.8
                                                    for q in connected)]
            self.assertTrue(reachable)
            connected.extend(reachable)
            pending = [p for p in pending if p not in reachable]

    def test_sprayed_processor_ports_and_extra_station(self):
        for source in ("belt", "box", "ils"):
            spray = Spray(3, "extra", source)
            one = best(51, 2318, spray=spray, warpers="auto")
            tile = one.row()
            arms = 3 if source == "ils" else 4
            self.assertEqual(one.arms, arms)
            self.assertEqual(tile.capacity * spray.yield_factor, 4500 * arms)
            self.assertEqual(one.count, arms * 60)
            self.assertEqual(tile.counts[2313], 2 * arms)
            self.assertEqual(tile.counts[2104], 1)
            self.assertEqual(tile.counts, Counter(b.item for b in tile.buildings))
            self.assertEqual(len(tile.ports), int(source == "belt"))
        # The fourth line with ILS spray is possible only with an auxiliary
        # ILS. In automatic mode both refill from regular storage.
        two = best(51, 2318, spray=Spray(3, "extra", "ils"), stations=2, warpers="auto")
        self.assertEqual((two.arms, two.estimate.counts[2104]), (4, 2))
        self.assertTrue(all(1210 in b.params[:30:6] for b in two.row().buildings if b.item == 2104))
        mixed = best(51, 2318, station="pls", spray=Spray(3, "extra", "ils"),
                     warpers="belt", stations=2).row()
        self.assertEqual((mixed.counts[2103], mixed.counts[2104]), (1, 1))
        self.assertEqual(sum("warper belt" in p for p in mixed.ports), 1)

    def test_full_storage_needs_an_extra_station_or_external_warpers(self):
        # Four motor materials, Mk.III spray and warpers cannot all fit in
        # five slots. Automatic service can use an external belt instead.
        spray = Spray(3, "speed", "ils")
        stock = list(options(97, 2318, spray=spray, warpers="ils"))
        self.assertTrue(stock)
        self.assertTrue(all(c.estimate.counts[2104] == 2 for c in stock))
        automatic = best(97, 2318, spray=spray, warpers="auto").row()
        self.assertEqual(automatic.counts[2104], 1)
        self.assertEqual(sum("warper belt" in p for p in automatic.ports), 1)
        # Explicit inlets must also reach a dedicated spray-only station.
        two = next(c.row() for c in options(97, 2318, spray=spray, warpers="belt")
                   if c.estimate.counts[2104] == 2)
        self.assertEqual(sum("warper belt" in p for p in two.ports), 2)
        self.assertEqual(Counter(b.item for b in two.buildings), two.counts)

    def test_warper_and_spray_must_not_compete_for_port(self):
        for warper in ("box", "belt"):
            plan = best(1, 2319, spray=Spray(3, "speed", "ils"), warpers=warper)
            self.assertEqual((plan.arms, plan.estimate.capacity), (5, 36000))
            row = plan.row()
            ports = row.buildings[0].params[192:240:4]
            self.assertEqual(Counter(ports), {1: 6, 2: 6})
            self.assertEqual(row.counts.get(2107, 0), int(warper == "box"))
            self.assertEqual(len(row.ports), int(warper == "belt"))
            self.assertEqual(row.counts, Counter(b.item for b in row.buildings))

    def test_one_spray_source_caps_whole_array(self):
        # 90 cans/min through one depot sorter, 12 charges each, four
        # ingredients per cycle. Do not grant this allowance to every arm.
        opts = list(options(51, 2318, spray=Spray(1, "speed", "box"), sorter=2011))
        self.assertTrue(any(p.arms == 4 for p in opts))
        self.assertEqual(max(p.estimate.capacity for p in opts), 270)

    def test_output_coater_counts_include_duplicate_belts_and_coproducts(self):
        # The extra-products variant may duplicate the output lane, with a
        # separate physical coater for each bank and one shared input coater.
        spray = Spray(3, "extra", "belt", True, target="both")
        split = next(c for c in options(1, 2319, spray=spray)
                     if c.arms == 4 and c.estimate.output_coaters == 8)
        tile = split.row()
        self.assertEqual(tile.output_coaters, 8)
        self.assertEqual(tile.counts[2313], 13)  # 8 outgoing, 4 incoming, 1 self-feed
        self.assertEqual(tile.counts, Counter(b.item for b in tile.buildings))
        for rid, mid in ((16, 2308), (32, 2317)):
            returns = Spray(3, "off", "box", target="outputs")
            tile = best(rid, mid, spray=returns).row()
            self.assertEqual((tile.counts[2313], tile.output_coaters), (8, 8))
            self.assertEqual(tile.capacity, best(rid, mid).estimate.capacity)

    def test_inherited_effect_has_no_local_delivery_or_repaint(self):
        inherited = Spray(3, "extra", "box", True, precoated=((1301, 1), (1302, 1)))
        tile = best(51, 2318, spray=inherited).row()
        self.assertEqual(tile.capacity * inherited.yield_factor, 18000)
        self.assertEqual(tile.output_coaters, 0)
        self.assertFalse({2313, 2101, 2107} & tile.counts.keys())
        partial = Spray(3, "extra", "belt", target="both", precoated=((1301, 1),))
        tile = best(51, 2318, spray=partial).row()
        self.assertEqual((tile.counts[2313], tile.output_coaters), (8, 4))

    def test_coproduct_ports_and_paste_limit(self):
        for rid, mid in ((16, 2308), (32, 2317)):
            candidate = best(rid, mid)
            outputs = RECIPES[rid].outputs
            tile = candidate.row()
            returns = Counter(b.params[0] for b in tile.buildings if b.item == 2003 and b.output == 0)
            self.assertEqual(returns, {item: 4 for item in outputs})
            self.assertEqual(tile.counts, Counter(b.item for b in tile.buildings))
        limited = list(options(51, 2318, limit=150))
        self.assertTrue(limited)
        self.assertTrue(all(len(p.row().buildings) <= 150 for p in limited))
        self.assertFalse(list(options(51, 2318, limit=1)))
        self.assertFalse(list(options(51, 2318, station="none")))
        self.assertFalse(list(options(75, 2902)))
