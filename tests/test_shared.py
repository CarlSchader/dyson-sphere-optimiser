import base64
from collections import Counter, defaultdict
from dataclasses import replace
from fractions import Fraction
import gzip
from itertools import product
from math import hypot
import struct
import unittest

from dsp.catalog import AUX_MACHINES, MACHINES, RECIPES, RESEARCH
from dsp.chain import plan
from dsp.codec import Building, encode
from dsp.proliferation import Spray
from dsp.shared import candidates, subplans
from dsp.upgrades import Upgrades


LATE = RESEARCH["late"]
EQUIPMENT = defaultdict(list)
for key in sorted(LATE.machines):
    EQUIPMENT[MACHINES[key].kind].append(MACHINES[key])


def factory(item, station="ils", *, equipment=EQUIPMENT, objective="buildings", sprays=None, **options):
    unit = plan(item, 1, LATE, inputs="raw", sprays=sprays)
    return list(candidates(unit, equipment, MACHINES[2003], station, objective=objective, **options))


def decoded(row):
    """Check actual wire references, not just the in-memory costing graph."""
    text = encode(row.buildings, "shared", 1301)
    data = gzip.decompress(base64.b64decode(text.split('"')[1]))
    offset = 47
    result = []
    for _ in range(struct.unpack_from("<i", data, 43)[0]):
        x, y, z, u, v, w, yaw, yaw2 = struct.unpack_from("<8f", data, offset + 5)
        item, model, out, src, dst_slot, src_slot = struct.unpack_from("<2h2i2b", data, offset + 37)
        recipe, cargo, length = struct.unpack_from("<3h", data, offset + 55)
        params = struct.unpack_from(f"<{length}i", data, offset + 61)
        result.append(Building(item, model, x, y, z, yaw, u, v, w, yaw2, recipe, cargo,
                               out, src, dst_slot, src_slot, params=params))
        offset += 61 + 4 * length
    return result


class SharedTests(unittest.TestCase):
    def test_every_board_stamp_has_physical_links_and_only_external_ports(self):
        for station in ("none", "pls", "ils"):
            variants = factory(1301, station)
            self.assertTrue(variants)
            for candidate in variants:
                with self.subTest(station=station, stages=candidate.stages):
                    row = candidate.row
                    bs = decoded(row)
                    self.assertEqual(Counter(b.item for b in bs), row.counts)
                    self.assertEqual(Counter(b.recipe for b in bs if b.recipe),
                                     {r: p.count for r, p in zip((1, 3, 50), candidate.stages)})
                    self.assertEqual(sum(MACHINES[b.item].kw for b in bs), candidate.power_kw)
                    marks = {b.params[0] for b in bs if b.item == 2003 and b.params}
                    self.assertEqual(marks, {1001, 1002, 1301})
                    if station == "none":
                        self.assertTrue(row.ports)
                        for b in row.buildings:
                            if b.item == 2003 and b.params:
                                self.assertTrue(any(f"({b.x},{b.y}):" in p and p.endswith(f"[{b.params[0]}]")
                                                    for p in row.ports))
                    else:
                        self.assertFalse(row.ports)
                        hub, = [b for b in bs if b.item in (2103, 2104)]
                        self.assertEqual(dict(zip(hub.params[:18:6], hub.params[1:18:6])),
                                         {1001: 2, 1002: 2, 1301: 1})
                    self.check_contacts(bs)

    def check_contacts(self, bs):
        tower, = [b for b in bs if b.item == 2201]
        used = set()
        feeds = defaultdict(set)
        for b in bs:
            if b.item != 2003:
                self.assertLessEqual(hypot(b.x - tower.x, b.y - tower.y), 8.34)
            if MACHINES[b.item].kind != "sorter":
                continue
            for index, slot, turn in ((b.input, b.input_from_slot, b.yaw),
                                      (b.output, b.output_to_slot, b.yaw + 180)):
                self.assertTrue(0 <= index < len(bs))
                if bs[index].recipe:
                    self.assertNotIn((index, slot), used)
                    used.add((index, slot))
                    self.assertEqual(slot, 1 + 3 * (((turn - bs[index].yaw) // 90) % 4))
                else:
                    self.assertEqual(slot, -1)
            direct = bool(bs[b.input].recipe and bs[b.output].recipe)
            self.assertEqual(b.params, (2 if direct else 1,))
            self.assertEqual(round(hypot(b.x - b.x2, b.y - b.y2) - 0.3 * direct), b.params[0])
            if direct:
                self.assertIn(b.filter_id, RECIPES[bs[b.input].recipe].outputs)
                self.assertEqual(bs[b.output].recipe, 50)
                feeds[b.output].add(b.filter_id)
        self.assertEqual(feeds, {i: {1101, 1104} for i, b in enumerate(bs) if b.recipe == 50})

    def test_two_machine_minimum_matches_exhaustive_relaxation(self):
        # Fix the two centres at (0,0) and (0,4) by symmetry. Exhaust ALL hub
        # sites on the ring, all ports and free central sockets. Allow paths to
        # overlap or ignore obstacles for a lower bound on the true belt count.
        minima = []
        for x, y in product(range(-6, 7), range(-6, 11)):
            if min(max(abs(x), abs(y - j)) for j in (0, 4)) != 6:
                continue
            ports = [(x + i, y + j) for d in (-1, 0, 1)
                     for i, j in ((4, d), (-4, d), (d, 4), (d, -4))]
            sockets = [[(-2, 0), (2, 0), (0, -2)], [(-2, 4), (2, 4), (0, 6)]]
            minima.append(sum(min(abs(a - i) + abs(b - j) for a, b in ports for i, j in group)
                              for group in sockets))
        # Two facilities, one pole, three arms, station, two three-belt mouths.
        lower = 7 + 6 + min(minima)
        self.assertEqual(lower, 15)
        for station in ("ils", "pls"):
            self.assertEqual(min(len(c.row.buildings) for c in factory(1201, station)), lower)
        self.assertEqual(min(len(c.row.buildings) for c in factory(1201, "none")), 10)

    def test_exact_power_frontier_against_all_tier_combinations(self):
        pairs = [c for c in factory(1201, objective="power") if all(s.count == 1 for s in c.stages)]
        exhaustive = []
        for m, a, s, t in product(EQUIPMENT["smelter"], EQUIPMENT["assembler"],
                                  EQUIPMENT["sorter"], EQUIPMENT["sorter"]):
            rate = min(m.speed, a.speed, s.speed / 2, t.speed) * 60
            exhaustive.append((rate, m.kw + a.kw + 2 * s.kw + t.kw + 60))
        for target, _ in exhaustive:
            expected = min(kw for r, kw in exhaustive if r >= target)
            self.assertEqual(min(c.power_kw for c in pairs if c.row.capacity >= target), expected)

    def test_direct_arms_bound_each_fan_in_and_fan_out(self):
        yellow = dict(EQUIPMENT, sorter=[MACHINES[2011]])
        rates = {tuple(p.count for p in c.stages): c.row.capacity
                 for c in factory(1201, "none", equipment=yellow)}
        self.assertEqual(rates, {(1, 1): 45, (1, 2): 90, (2, 1): 90, (2, 2): 180})
        steel = factory(1103, equipment=yellow)
        self.assertEqual(next(c.row.capacity for c in steel if all(p.count == 1 for p in c.stages)), 15)
        slow = replace(MACHINES[2001], speed=Fraction(1, 2))
        unit = plan(1201, 1, LATE, inputs="raw")
        self.assertEqual(max(c.row.capacity for c in candidates(unit, yellow, slow, "none")), 60)
        best = max(factory(1301, "none"), key=lambda c: c.row.capacity)
        self.assertEqual(best.row.capacity, 180)
        self.assertEqual(tuple(p.count for p in best.stages), (2, 1, 1))
        # Three suppliers feed the assembler on different faces, not a row.
        self.assertEqual(Counter(b.filter_id for b in best.row.buildings if b.params == (2,)),
                         {1101: 2, 1104: 1})

    def test_input_spray_on_an_upstream_supplier(self):
        for source in ("ils", "pls", "box", "belt"):
            spray = Spray(3, "extra", source, True)
            self.assertFalse(factory(1301, sprays={50: spray}))
            c, = factory(1301, sprays={1: spray})
            self.assertEqual(c.row.capacity, 150)
            self.assertEqual(c.row.counts[2313], 2)  # iron and self, no downstream spray
            self.assertEqual(c.row.counts[2104], 1)
            self.assertEqual(bool(c.row.ports), source == "belt")
            nodes = {(b.x, b.y, b.z) for b in c.row.buildings if b.item == 2003}
            for b in c.row.buildings:
                if b.item == 2313:
                    self.assertIn((b.x - 1, b.y, 1), nodes)
                    for dx in range(-2, 3):
                        self.assertIn((b.x + dx, b.y, 0), nodes)

    def test_a_required_intermediate_coater_can_never_be_bypassed(self):
        spray = Spray(3, "extra", "belt")
        for target in ("outputs", "both"):
            for recipes in ((1,), (1, 5)):
                unit = plan(1201, 1, LATE, inputs="raw", sprays=dict.fromkeys(recipes, spray),
                            spray_target=target)
                self.assertFalse(list(subplans(unit)))
                self.assertFalse(list(candidates(unit, EQUIPMENT, MACHINES[2003], "ils")))
        # Partially merge raw circuit boards: copper can still be direct-fed,
        # but iron ingots have to arrive from the painted-output module.
        boards = plan(1301, 1, LATE, inputs="raw", sprays={1: spray}, spray_target="outputs")
        self.assertEqual([p.recipe_ids for _, _, p in subplans(boards)], [(3, 50)])

    def test_external_outputs_cross_the_coater_after_the_sorter(self):
        options = Upgrades(pile_sorter=5, station_stacking=1)
        for station, source in product(("none", "ils"), ("belt", "box", "ils", "pls")):
            spray = Spray(3, "extra", source, True)
            unit = plan(1201, 1, LATE, inputs="raw", sprays={5: spray}, spray_target="outputs")
            self.assertEqual(unit.stages[-1].spray.mode, "off")
            self.assertEqual(unit.imports, {1001: 1, 1143: Fraction(1, 74)})
            stamps = list(candidates(unit, EQUIPMENT, MACHINES[2003], station, upgrades=options))
            self.assertTrue(stamps)
            for c in stamps:
                bs = decoded(c.row)
                coaters = {(b.x, b.y, b.z) for b in bs if b.item == 2313}
                self.assertEqual(c.row.output_coaters, c.stages[-1].count)
                self.assertEqual(len(coaters), c.row.output_coaters + 1)  # plus self-feed
                # The peak is set by pile unloading, not by station output.
                base = sum((MACHINES.get(b.item) or AUX_MACHINES[b.item]).kw for b in bs if b.item != 2313)
                feed_stack = {"box": 4, "belt": 1, "ils": 2, "pls": 2}[source]
                self.assertEqual(c.power_kw, base + 90 * (4 * c.row.output_coaters + feed_stack))
                returns = [b for b in bs if b.filter_id == 1201 and b.item == 2014]
                self.assertEqual(len(returns), c.row.output_coaters)
                for arm in returns:
                    cargo, visits = bs[arm.output], 0
                    for _ in range(len(bs)):
                        visits += (cargo.x, cargo.y, cargo.z) in coaters
                        if cargo.output == -1 or bs[cargo.output].item == 2104:
                            break
                        cargo = bs[cargo.output]
                    self.assertEqual(cargo.params, (1201, 0))
                    self.assertEqual(visits, 1)

    def test_inherited_bonus_needs_no_local_supply_or_self_feed(self):
        # Iron supplies both gear and belt production. Only the gears get all
        # inputs pre-coated. Their own *unpainted* output can travel directly.
        unit = plan(2001, 1, LATE, inputs="raw", sprays={1: Spray(3, "extra", "box", True)},
                    spray_target="outputs")
        (_, _, group), = subplans(unit)
        self.assertEqual(group.recipe_ids, (5, 84))
        self.assertEqual(group.imports, {1101: Fraction(14, 15)})
        self.assertEqual(group.stages[0].spray.mode, "extra")
        self.assertEqual(group.stages[0].spray_rate, 0)
        stamps = list(candidates(group, EQUIPMENT, MACHINES[2003], "ils"))
        self.assertTrue(stamps)
        for c in stamps:
            self.assertTrue(c.row.counts.keys().isdisjoint(AUX_MACHINES))
            self.assertEqual(c.row.output_coaters, 0)
            base = sum(MACHINES[b.item].kw for b in c.row.buildings)
            gear = c.stages[0]
            self.assertEqual(c.power_kw, base + gear.machine.kw * gear.count * Fraction(3, 2))

    def test_station_upgrade_only_affects_actual_incoming_belts(self):
        stone = plan(1105, 1, LATE, inputs="raw", recipes={1003: 34})
        gear = plan(1201, 1, LATE, inputs="raw")
        conveyor = plan(2001, 1, LATE, inputs="raw", imports=frozenset({1101}))
        yellow = dict(EQUIPMENT, sorter=[MACHINES[2011]])
        for level, station in product(range(4), ("none", "pls", "ils")):
            options = Upgrades(station_stacking=level)
            for unit, expected in ((stone, 6 if level and station != "none" else Fraction(9, 2)),
                                   (gear, 45), (conveyor, 90)):
                # Stone smelting requires 20 stone per final silicon. Gear is
                # direct-arm limited; the conveyor is output-arm limited.
                stamps = candidates(unit, yellow, MACHINES[2003], station, upgrades=options)
                c = next(c for c in stamps if all(p.count == 1 for p in c.stages))
                self.assertEqual(c.row.capacity, expected)
                hubs = [b for b in decoded(c.row) if b.item in (2103, 2104)]
                self.assertEqual([b.params[328] for b in hubs], [] if station == "none" else [1 + level])

    def test_pile_discharge_sets_its_own_output_belt_limit(self):
        # Three belts per craft at 3x, enough iron and gears. A plain yellow
        # discharge line fits only 360/min even when the inputs are stacked.
        unit = plan(2001, 1, LATE, inputs="raw", imports=frozenset({1101}))
        machines = dict(assembler=[MACHINES[2318]], sorter=[MACHINES[2014]])
        for level, expected in ((0, 360), (6, 540)):
            options = Upgrades(pile_sorter=level, station_stacking=3)
            stamps = candidates(unit, machines, MACHINES[2001], "ils", upgrades=options)
            c = next(c for c in stamps if all(p.count == 1 for p in c.stages))
            self.assertEqual(c.row.capacity, expected)

    def test_direct_pile_transfer_is_not_a_belt_discharge(self):
        # Overclock the test machines to isolate the reach-two transfer cap.
        fast = dict(assembler=[replace(MACHINES[2305], speed=Fraction(10))],
                    smelter=[replace(MACHINES[2315], speed=Fraction(10))], sorter=[MACHINES[2014]])
        for level, expected in ((0, 400), (5, 400), (6, 600)):
            stamps = factory(1201, equipment=fast, upgrades=Upgrades(level, 3))
            pair = next(c for c in stamps if all(p.count == 1 for p in c.stages))
            self.assertEqual(pair.row.capacity, expected)

    def test_coater_draw_uses_each_physical_source(self):
        options = Upgrades(pile_sorter=5, station_stacking=3)
        equipment = dict(EQUIPMENT, assembler=[MACHINES[2318]])
        mixed = False
        for station, source in product(("none", "pls"), ("ils", "box", "belt")):
            spray = Spray(3, "extra", source, True)
            unit = plan(1142, 1, RESEARCH["all"], inputs="raw", imports={1112}, sprays={106: spray})
            stamps = list(candidates(unit, equipment, MACHINES[2003], station,
                                     objective="power", upgrades=options))
            self.assertTrue(stamps)
            for c in stamps:
                bs = c.row.buildings
                base = sum((MACHINES.get(b.item) or AUX_MACHINES[b.item]).kw for b in bs if b.item != 2313)
                extra = sum(MACHINES[b.item].kw * Fraction(3, 2) for b in bs if b.recipe == 106)
                ingredient = (4 if station == "pls" else 1) * c.stages[0].count
                pile_box = any(b.item == 2014 and bs[b.input].item == 2101 for b in bs)
                self_feed = 4 if source == "ils" or pile_box else 1
                self.assertEqual(c.power_kw, base + extra + 90 * (ingredient + self_feed))
                mixed |= source == "box" and not pile_box and 2014 in c.row.counts
        self.assertTrue(mixed)  # pile sorter on production; ordinary arm on the box

    def test_subplans_never_hide_a_supplier_needed_elsewhere(self):
        raw = plan(1303, 1, LATE, inputs="raw")
        groups = {p.recipe_ids: (ids, rate, p) for ids, rate, p in subplans(raw)}
        # Copper ingots feed the boards AND the microcrystalline components.
        self.assertFalse(any(3 in recipes[:-1] for recipes in groups))
        ids, rate, pair = groups[1, 50]
        self.assertEqual(ids, (0, 3))  # nonconsecutive stages
        self.assertEqual(rate, 2)
        self.assertEqual(pair.imports, {1001: 1, 1104: Fraction(1, 2)})
        self.assertIn((1, 50, 51), groups)
        self.assertIn((59, 53, 51), groups)
        self.assertIn((50, 53, 51), groups)
        spray = Spray(3, "extra", "belt")
        raw = plan(1303, 1, LATE, inputs="raw", sprays={1: spray, 51: spray})
        groups = {p.recipe_ids: (rate, p) for _, rate, p in subplans(raw)}
        self.assertFalse(any(51 in recipes for recipes in groups))
        rate, pair = groups[1, 50]
        self.assertEqual(rate, Fraction(8, 5))
        self.assertEqual(pair.imports, {1001: Fraction(4, 5), 1104: Fraction(1, 2), 1143: Fraction(1, 75)})
