import base64
import gzip
import struct
import unittest
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import combinations, permutations, product
from math import hypot

from dsp import layout, spatial
from dsp._routing import shortest
from dsp.catalog import MACHINES, RECIPES
from dsp.codec import Building, encode
from dsp.proliferation import Spray


def args(recipe, station, count, belt=2003, sorter=2013):
    r = RECIPES[recipe]
    machine = 2315 if r.kind == "smelter" else 2305
    return r, MACHINES[machine], MACHINES[belt], MACHINES[sorter], station, count


def decode(tile):
    """Read the encoded v1 records, including translated coordinates and links."""
    text = encode(tile.buildings, "spatial", 1101)
    raw = gzip.decompress(base64.b64decode(text.split('"')[1], validate=True))
    offset = 47
    result = []
    for _ in range(struct.unpack_from("<i", raw, 43)[0]):
        (x, y, z, x2, y2, z2, yaw, yaw2, item, model, out, src, to_slot, from_slot,
         _, _, _, _, recipe, filter_id, length) = struct.unpack_from("<8f2h2i6b3h", raw, offset + 5)
        params = struct.unpack_from(f"<{length}i", raw, offset + 61)
        result.append(Building(item, model, x, y, z, yaw, x2, y2, z2, yaw2, recipe=recipe,
                               output=out, input=src, output_to_slot=to_slot,
                               input_from_slot=from_slot, filter_id=filter_id, params=params))
        offset += 61 + 4 * length
    return result


def tiny_bills(count):
    """Independent exhaustive two-lane smelter model in a seven-by-ten box.

    Straight west-connected tracks at y=-1,0, pivot x>=1. Consider every
    placement against either bank or on the east end and every pairing of
    front sockets to tracks. Require distinct arm columns on the same bank,
    collision-free bodies/arms and one free, powered interior tower site.
    """
    choices = []
    for x in range(1, 6):
        for y in (-3, 2, -1, 0):
            body = set(product(range(x - 1, x + 2), range(y - 1, y + 2)))
            if y in (-1, 0):
                if x >= 3:
                    choices.append((body, {(x - 2, -1), (x - 2, 0)}, (x - 2, x - 2)))
                continue
            for a, b in permutations(range(max(1, x - 1), x + 2), 2):
                arms = {(a, -1), (b, 0), (a, 0) if y == 2 else (b, -1)}
                choices.append((body, arms, (a, b)))
    for group in combinations(choices, count):
        objects = [body | arms for body, arms, _ in group]
        if any(a & b for a, b in combinations(objects, 2)):
            continue
        ends = [max(p[2][i] for p in group) for i in (0, 1)]
        tracks = {(x, i - 1) for i, end in enumerate(ends) for x in range(end + 1)}
        if any(body & tracks for body, _, _ in group):
            continue
        occupied = set.union(*objects)
        free = set(product(range(1, 6), range(-4, 4))) - occupied - tracks
        if any(all(hypot(x - i, y - j) <= 8 for i, j in occupied) for x, y in free):
            yield count * 3 + len(tracks) + 1


class SpatialTests(unittest.TestCase):
    def test_shortest_against_all_tiny_obstacle_maps(self):
        # Independent simple-path enumeration, including impossible routes.
        cells = set(product(range(3), range(-1, 2)))
        start, end = (0, 0), (2, 0)
        gates = sorted(cells - {start, end})
        for mask in range(1 << len(gates)):
            closed = {p for bit, p in enumerate(gates) if mask & (1 << bit)}
            blocked = closed | set(product(range(3), (-2, 2)))
            stack = [(start,)]
            lengths = []
            while stack:
                path = stack.pop()
                if path[-1] == end:
                    lengths.append(len(path))
                    continue
                x, y = path[-1]
                for q in cells - closed - set(path):
                    if abs(q[0] - x) + abs(q[1] - y) == 1:
                        stack.append((*path, q))
            actual = shortest(start, end, blocked)
            self.assertEqual(len(actual), min(lengths, default=0))
            self.assertTrue(blocked.isdisjoint(actual))

    def test_exhaustive_tiny_bills_and_improvement(self):
        for count in (1, 2):
            inputs = args(1, "none", count)
            best = min(sum(s.counts.values()) for s in spatial.candidates(*inputs)
                       if s.width <= 7 and s.height <= 10)
            self.assertEqual(best, min(tiny_bills(count)))
            self.assertLess(best, sum(layout.estimate(*inputs).counts.values()))
        # At full board rate a two-sided PLS tile wins in both cost and area.
        inputs = args(50, "pls", 2, sorter=2014)
        baseline = layout.estimate(*inputs)
        variants = spatial.candidates(*inputs)
        index = min((i for i, v in enumerate(variants) if v.capacity >= baseline.capacity),
                    key=lambda i: sum(variants[i].counts.values()))
        tile = spatial.row(*inputs, index)
        self.assertLess(len(tile.buildings), sum(baseline.counts.values()))
        self.assertLess(tile.width * tile.height, baseline.width * baseline.height)
        self.assertEqual({b.yaw for b in tile.buildings if b.recipe}, {0, 180})
        self.assertEqual(sum(bool(b.params) for b in tile.buildings if b.item == 2003), 3)

    def test_shared_limits_and_routed_alternative(self):
        # 360/min yellow belt is shared across *both* banks, not per machine.
        values = spatial.candidates(*args(50, "none", 10, belt=2001))
        self.assertTrue(values)
        self.assertEqual({s.capacity for s in values}, {180})
        extra = Spray(3, "extra", "belt")
        sprayed = spatial.candidates(*args(50, "pls", 10, belt=2001), spray=extra)
        self.assertEqual({s.capacity for s in sprayed}, {144})
        # Yellow sorters make the three-deep compact layout slower than a
        # longer route with elbows that serves the two faces of each machine.
        inputs = args(50, "none", 2, sorter=2011)
        scores = spatial.candidates(*inputs)
        i = max(range(len(scores)), key=lambda k: scores[k].capacity)
        self.assertEqual((min(s.capacity for s in scores), scores[i].capacity), (Fraction(75, 2), 90))
        bent = spatial.row(*inputs, i)
        self.assertTrue(any(b.item == 2003 and b.yaw % 90 == 45 for b in bent.buildings))

    def test_unbalanced_machines_use_their_own_sorter_limits(self):
        # The terminal machine has only short sorters. 45 + 90 ingots/min,
        # not twice 45. Boards produce two items per cycle.
        for rid, budget in ((1, 20), (50, 31)):
            inputs = args(rid, "ils", 2, sorter=2011)
            best = max(s.capacity for s in spatial.candidates(*inputs)
                       if sum(s.counts.values()) <= budget)
            quantity, = RECIPES[rid].outputs.values()
            self.assertEqual(quantity * best, 135)

    def test_decode_power_routing_and_capacity(self):
        cases = product((1, 5, 50, 66, 97), ("none", "pls", "ils"), (1, 2, 3, spatial.MAX_COUNT))
        for rid, station, count in cases:
            inputs = args(rid, station, count)
            scores = spatial.candidates(*inputs)
            self.assertTrue(scores)
            # Check the least expensive and fastest offered variants without
            # relying on positional template IDs.
            picks = {min(range(len(scores)), key=lambda i: sum(scores[i].counts.values())),
                     max(range(len(scores)), key=lambda i: scores[i].capacity)}
            for i in picks:
                with self.subTest(rid=rid, station=station, count=count, variant=i):
                    tile = spatial.row(*inputs, i)
                    bs = decode(tile)
                    self.assertEqual(scores[i].counts, Counter(b.item for b in bs))
                    self.assertEqual(tile.capacity, scores[i].capacity)
                    self.check_routes(bs, tile, *inputs)

    def check_routes(self, bs, tile, recipe, machine, belt, sorter, station, count):
        poles = [b for b in bs if b.item == 2201]
        used = set()
        for b in bs:
            if b.item != sorter.id:
                self.assertNotIn((b.x, b.y), used)
                used.add((b.x, b.y))
            if b.item not in (belt.id, 2201):
                self.assertLessEqual(min(hypot(b.x - p.x, b.y - p.y) for p in poles), 8.34)
        for i, p in enumerate(poles[1:], 1):
            self.assertTrue(3 <= min(hypot(p.x - q.x, p.y - q.y) for q in poles[:i]) <= 17)
        belts = {i for i, b in enumerate(bs) if b.item == belt.id}
        incoming = Counter(bs[i].output for i in belts if bs[i].output in belts)
        self.assertTrue(all(v == 1 for v in incoming.values()))
        labels = {}
        for start in belts - incoming.keys():
            path = []
            i = start
            while i in belts:
                self.assertNotIn(i, labels)
                labels[i] = None
                path.append(i)
                j = bs[i].output
                if j in belts:
                    self.assertTrue(0.8 < hypot(bs[i].x - bs[j].x, bs[i].y - bs[j].y) < 1.1)
                i = j
            item, = [bs[j].params[0] for j in path if bs[j].params]
            labels.update(dict.fromkeys(path, item))
            first, last = bs[path[0]], bs[path[-1]]
            demand = item in recipe.inputs
            if station == "none":
                self.assertEqual((first.input, last.output), (-1, -1))
                self.assertTrue(any(p.startswith("west ") and p.endswith(f"[{item}]")
                                    for p in tile.ports))
            else:
                self.assertEqual((first.input, last.output), (0, -1) if demand else (-1, 0))
                slot = first.input_from_slot if demand else last.output_to_slot
                hub = bs[0].params
                self.assertEqual(hub[192 + 4 * slot], 1 if demand else 2)
                if demand:
                    self.assertEqual(hub[6 * (hub[193 + 4 * slot] - 1)], item)
        self.assertEqual(labels.keys(), belts)
        amounts = recipe.inputs | recipe.outputs
        uses = defaultdict(dict)
        for b in (b for b in bs if b.item == sorter.id):
            demand = b.input in labels
            j, k = (b.output, b.input) if demand else (b.input, b.output)
            self.assertEqual(bs[j].recipe, recipe.id)
            self.assertEqual(b.filter_id, 0 if demand else labels[k])
            self.assertIn(labels[k], recipe.inputs if demand else recipe.outputs)
            reach = round(hypot(b.x - b.x2, b.y - b.y2))
            self.assertEqual(b.params, (reach,))
            self.assertNotIn(labels[k], uses[j])
            uses[j][labels[k]] = reach
        self.assertEqual(len(uses), count)
        for items in uses.values():
            self.assertEqual(items.keys(), amounts.keys())

        # Reassign every permutation to these physical lanes independently.
        # This checks both the decoded rate and the choice of assignment.
        def capacity(quantities):
            total = 0
            for spans in uses.values():
                rates = [sorter.speed / spans[item] / q for item, q in zip(amounts, quantities)]
                total += min(machine.speed / recipe.seconds, *rates)
            return 60 * min(total, belt.speed / max(quantities))

        self.assertEqual(tile.capacity, capacity(tuple(amounts.values())))
        self.assertEqual(tile.capacity, max(map(capacity, permutations(amounts.values()))))

    def test_coated_bills_and_connections(self):
        cases = product((50, 97), ("belt", "box", "pls", "ils"), (False, True), ("none", "pls", "ils"))
        for rid, source, self_feed, station in cases:
            spray = Spray(3, "speed", source, self_feed)
            inputs = args(rid, station, 3)
            estimates = spatial.candidates(*inputs, spray=spray)
            i = min(range(len(estimates)), key=lambda k: sum(estimates[k].counts.values()))
            tile = spatial.row(*inputs, i, spray=spray)
            self.assertEqual(Counter(b.item for b in tile.buildings), estimates[i].counts)
            feeds = len(RECIPES[rid].inputs)
            self.assertEqual(tile.counts[2313], feeds + int(self_feed))
            if source == station == "pls":
                self.assertEqual(tile.counts[2103], 2 if rid == 97 else 1)
            paths = {(b.x, b.y, b.z): b for b in tile.buildings if b.item == 2003}
            for b in tile.buildings:
                if b.recipe:
                    self.assertEqual(b.params, (1,))
                if b.item == 2313:
                    self.assertEqual(paths[b.x, b.y, 0].yaw, b.yaw)
                    self.assertIn(paths[b.x - 1, b.y, 1].yaw, (0, 180))
            self.assertEqual(len(tile.ports), (feeds + 1) * int(station == "none") + int(source == "belt"))

    def test_unsupported_combinations_do_not_displace_rows(self):
        for inputs in (args(10, "none", 1), args(40, "pls", 1), args(50, "ils", 0),
                       args(1, "none", spatial.MAX_COUNT + 1)):
            self.assertEqual(spatial.candidates(*inputs), ())
        with self.assertRaisesRegex(ValueError, "variant"):
            spatial.row(*args(1, "none", 1), -1)
