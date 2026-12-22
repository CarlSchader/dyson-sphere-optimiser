"""Wire-level verification of research-mode Matrix Lab blueprints (`--science`)."""

from collections import Counter, defaultdict
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from fractions import Fraction
from io import StringIO
from math import hypot
import unittest
from unittest.mock import patch

from dsp import RESEARCH, Science, generate, generate_science, lat_layout, science_arrays
from dsp.catalog import AUX_MACHINES, MACHINES
from dsp.cli import main
from dsp.planet import latitude, scale_x
from dsp.proliferation import Spray
from dsp.science import COLORED_MATRICES, research_recipe
from tests.test_slice_codec import read_slice


NO_FOG = RESEARCH["all-no-fog-machines"]
WHITE_1ILS = dict(
    optimize="throughput", station="ils", max_stations=1,
    research=NO_FOG, warpers="auto", proliferator=3, spray_delivery="auto",
)


def _cli(*args):
    out, err = StringIO(), StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = main(list(args))
    return rc, out.getvalue(), err.getvalue()


class ScienceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.white_plain = generate_science(**WHITE_1ILS)
        cls.white_dense = generate_science(**WHITE_1ILS, compact="dense")

    def check_research_export(self, result, text, *, single_stamp=True):
        """Decode native records and verify research-mode labs, feeds and services."""
        self.assertIsInstance(result.science, Science)
        module, = result.modules
        matrices = set(result.science.matrices)
        header, areas, records = read_slice(text)
        expected_counts = result.counts if single_stamp else Counter(b.item for b in module.row.buildings)
        self.assertEqual(Counter(l[0] for _, l, _ in records), expected_counts)

        # Stations: research mode has zero product returns, demand slots only.
        hubs = {p[0]: (l[0], t) for p, l, t in records if l[0] in (2103, 2104)}
        for kind_id, params in hubs.values():
            expected_charge = 5_000_000 if kind_id == 2104 else 1_000_000
            self.assertEqual(params[320], expected_charge)
            self.assertEqual(params[330:332], (1, int(kind_id == 2104)))
            self.assertEqual(params[328], result.research.upgrades.station_stack)
            for j in range(0, 30, 6):
                if params[j]:
                    self.assertEqual(params[j + 1], 2)  # every slot is demand

        belts = {p[0] for p, l, _ in records if l[0] in (2001, 2002, 2003)}
        cells = {records[i][0][2:5]: i for i in belts}
        self.assertEqual(len(cells), len(belts))
        poles = {p[2:4] for p, l, _ in records if l[0] == 2201}
        self.assertEqual(len(poles), expected_counts[2201])

        lab_id = module.machine.id
        lat = result.latitude
        root_y = lat.row - header[2] if lat else 0
        seg = areas[0][3]

        def metric_dist(x1, y1, x2, y2):
            sx = scale_x(root_y + (y1 + y2) / 2, seg) if lat else 1
            return hypot((x1 - x2) * sx, y1 - y2)

        towers, contacts, sockets = defaultdict(list), defaultdict(list), defaultdict(set)
        coated, self_coaters = {}, []
        distributors = {}
        belt_transfers = []
        for p, links, params in records:
            i, _, x, y, z, x2, y2, z2, yaw, _ = p
            item, _, out, src, to_slot, from_slot = links[:6]
            if item in (lab_id, 2103, 2104, 2011, 2012, 2013, 2014, 2313, 2107):
                self.assertTrue(any(max(metric_dist(x, y, u, v), metric_dist(x2, y2, u, v)) <= 8.34
                                    for u, v in poles))
            if item in (2901, 2902):
                self.assertEqual(item, lab_id)
                self.assertEqual((links[10], params, links[4:8]), (0, (2, 0), (14, 15, 15, 14)))
                towers[x, y].append(i)
            elif item == 2313:
                self.assertIn(yaw, (90, 270))
                lower = cells[x, y, 0]
                upper = cells[x - 1 if yaw == 90 else x + 1, y, 1]
                self.assertNotIn(lower, coated)
                coated[lower] = upper
            elif item == 2107:
                depot = src
                self.assertEqual((z, from_slot, to_slot), (1.875, 13, 0))
                self.assertEqual(params[:4], (0, 2, 150_000, 1))
                self.assertEqual(records[depot][1][0], 2101)
                self.assertEqual(records[depot][2][10:40], (links[11],) * 30)
                distributors[depot] = links[11]
            elif item in (2011, 2012, 2013, 2014):
                # Research labs must NEVER have an output sorter!
                self.assertNotIn(records[src][1][0], (2901, 2902))
                if records[out][1][0] in (2901, 2902):
                    self.assertIn(src, belts)
                    self.assertEqual((records[out][0][4], from_slot, links[6:8], links[11]),
                                     (0, -1, (0, 1), 0))
                    self.assertIn(to_slot, range(12))
                    self.assertNotIn(to_slot, sockets[out])
                    sockets[out].add(to_slot)
                    self.assertEqual(params, (round(hypot(x2 - x, y2 - y)),))
                    self.assertEqual((z, z2), (0, 0))
                    contacts[src].append(out)
                elif src in distributors:
                    self.assertIn(out, belts)
                    self.assertEqual(links[11], distributors[src])
                    belt_transfers.append((src, out, links[11]))
                else:
                    # Belt-to-belt self-spray return arm.
                    self.assertIn(src, belts)
                    self.assertIn(out, belts)
                    self.assertEqual((from_slot, to_slot), (-1, -1))
                    belt_transfers.append((src, out, links[11]))

        # Verify every vertical tower chain and non-overlapping 5x5 footprints.
        body = set()
        heights = {}
        for (x, y), ids in towers.items():
            footprint = {(round(x) + dx, round(y) + dy) for dx in range(-2, 3) for dy in range(-2, 3)}
            self.assertTrue(body.isdisjoint(footprint))
            body.update(footprint)
            ids.sort(key=lambda idx: records[idx][0][4])
            heights[ids[0]] = len(ids)
            for level, idx in enumerate(ids):
                p, l, _ = records[idx]
                self.assertEqual((p[4], p[8]), (3 * level, records[ids[0]][0][8]))
                self.assertEqual(l[2:4], (-1, ids[level - 1] if level else -1))
        self.assertTrue(body.isdisjoint((round(u), round(v)) for u, v in poles))
        self.assertTrue(body.isdisjoint((round(x), round(y)) for x, y, z in cells if z == 0))
        if single_stamp:
            self.assertCountEqual(heights.values(), module.lab_layers)
            self.assertEqual(sum(heights.values()), module.count)
        self.assertEqual(set(heights), set(sockets))
        for base in heights:
            self.assertEqual(len(sockets[base]), len(matrices))

        # Connected power network on single stamps.
        if single_stamp and poles:
            pole_list = list(poles)
            seen_poles = {pole_list[0]}
            queue = [pole_list[0]]
            while queue:
                u, v = queue.pop()
                for q in pole_list:
                    if q not in seen_poles and metric_dist(q[0], q[1], u, v) <= 17.88:
                        seen_poles.add(q)
                        queue.append(q)
            self.assertEqual(seen_poles, poles)

        # Walk every directed belt chain.
        predecessors = Counter(records[i][1][2] for i in belts if records[i][1][2] in belts)
        self.assertTrue(all(n == 1 for n in predecessors.values()))
        spray = module.stage.spray
        spray_item = spray.item if spray else None
        per_lab = Fraction(3600 * (1 + result.science.research_speed), result.science.hashes_per_matrix)
        belt_cap = 60 * result.research.upgrades.belt_rate(module.belt, module.sorter, result.station, True)
        seen_belts, spray_nodes = set(), set()
        used_ports = set()
        supplied_by_base = defaultdict(set)
        delivered_by_matrix = Counter()
        warper_feeds = 0
        for first in belts - predecessors.keys():
            path = []
            i = first
            while i in belts:
                self.assertNotIn(i, seen_belts)
                seen_belts.add(i)
                path.append(i)
                j = records[i][1][2]
                if j in belts:
                    a, b = records[i][0], records[j][0]
                    self.assertLess(hypot(a[2] - b[2], a[3] - b[3]), 1.3 if lat else 1.15)
                    self.assertLessEqual(abs(a[4] - b[4]), .51)
                i = j
            src = records[first][1][3]
            if i in hubs:
                # Only Space Warper (1210) feeds may enter a hub; zero product returns!
                self.assertEqual(src, -1)
                self.assertEqual(records[first][2], (1210, 0))
                port = records[path[-1]][1][4]
                self.assertNotIn((i, port), used_ports)
                used_ports.add((i, port))
                _, params = hubs[i]
                self.assertEqual(params[192 + 4 * port:194 + 4 * port], (2, 0))
                warper_feeds += 1
                continue
            self.assertEqual(i, -1)
            signal = records[first][2]
            if src in hubs:
                port = records[first][1][5]
                self.assertNotIn((src, port), used_ports)
                used_ports.add((src, port))
                _, params = hubs[src]
                direction, slot = params[192 + 4 * port:194 + 4 * port]
                self.assertEqual(direction, 1)
                item = params[6 * (slot - 1)]
                self.assertEqual(signal, (item, 0))
            else:
                self.assertEqual(src, -1)
                item = signal[0] if signal else None
            if item == spray_item or (item is None and spray_item is not None):
                spray_nodes.update(path)
                for node in path:
                    if node in coated:
                        self_coaters.append(node)
                continue
            self.assertIn(item, matrices)
            taps = [k for k, node in enumerate(path) if node in coated]
            self.assertEqual(len(taps), int(spray is not None))
            load = Fraction(0)
            for k, node in enumerate(path):
                for base in contacts[node]:
                    if taps:
                        self.assertGreater(k, taps[0])
                    self.assertNotIn(item, supplied_by_base[base])
                    supplied_by_base[base].add(item)
                    load += per_lab * heights[base]
            self.assertGreater(load, 0)
            self.assertLessEqual(load, belt_cap)
            delivered_by_matrix[item] += load

        self.assertEqual(seen_belts, belts)
        for base in heights:
            self.assertEqual(supplied_by_base[base], matrices)
        for item in matrices:
            per_stamp = result.rate / (module.repeat if single_stamp else 1)
            self.assertGreaterEqual(delivered_by_matrix[item], per_stamp)
        if spray:
            self.assertEqual(len(self_coaters), int(spray.self_spray))
            self.assertLessEqual(set(coated.values()), spray_nodes)
            if spray.self_spray:
                self.assertTrue(any(src in spray_nodes and dst in spray_nodes and tag == spray_item
                                    for src, dst, tag in belt_transfers))
        else:
            self.assertFalse(coated)
        flow = result.station_flow
        self.assertEqual((flow.product_ports, flow.returned), (0, 0))
        if result.station != "none":
            self.assertEqual(flow.delivered, result.rate)
        return header, areas, records

    def test_white_fixed_rate_and_identical_lab_tier_speed(self):
        rc, out, err = _cli("--science", "--rate", "3600")
        self.assertEqual(rc, 0)
        text, = out.splitlines()
        self.assertTrue(text.startswith("BLUEPRINT:"))
        self.assertIn("Research: Universe Matrix 3600/min", err)
        self.assertIn("Research Speed L3, 900 hashes/matrix", err)
        self.assertIn("3240000 Hash/min (54000 Hash/s)", err)
        self.assertIn("product returns: 0", err)

        auto = generate_science(rate=3600)
        mk1 = generate_science(rate=3600, use=2901)
        mk2 = generate_science(rate=3600, use=2902)
        self.assertEqual((auto.modules, auto.power_kw, auto.science), (mk1.modules, mk1.power_kw, mk1.science))
        self.assertEqual(text, auto.modules[0].blueprint)
        self.assertEqual(auto.modules[0].machine.id, 2901)
        self.assertEqual(mk2.modules[0].machine.id, 2902)
        # Both lab tiers consume identical matrices/min (1x research speed),
        # while Self-evolution Labs draw 4x active lab power (1920 vs 480 kW).
        self.assertEqual((mk1.rate, mk2.rate), (3600, 3600))
        self.assertEqual((mk1.counts[2901], mk2.counts[2902]), (225, 225))
        self.assertEqual(mk1.science, mk2.science)
        self.assertEqual(mk2.power_kw - mk1.power_kw, 225 * (1920 - 480))
        self.check_research_export(mk1, mk1.modules[0].blueprint)
        self.check_research_export(mk2, mk2.modules[0].blueprint)

    def test_white_one_ils_throughput_compaction_proliferation_and_self_spray(self):
        args = ["--science", "--optimize", "throughput", "--station", "ils", "--max-stations", "1",
                "--research", "all-no-fog-machines", "--dense", "--warpers", "auto",
                "--proliferator", "3", "--spray-delivery", "auto"]
        rc, out, err = _cli(*args)
        self.assertEqual(rc, 0)
        text, = out.splitlines()
        dense = self.white_dense
        plain = self.white_plain
        self.assertEqual(text, dense.modules[0].blueprint)
        self.assertIn("Universe Matrix 86400/min", err)
        self.assertIn("effective 97200000 Hash/min (1620000 Hash/s)", err)
        self.assertIn("extra hashes", err)
        self.assertNotIn("belt input (", err)

        self.assertEqual((dense.rate, dense.stations), (86_400, 1))
        self.assertEqual(dense.science.base_hash_rate, 77_760_000)
        self.assertEqual(dense.science.hash_rate, 97_200_000)  # +25% extra hashes
        self.assertEqual(dense.science.hash_per_sec, 1_620_000)
        self.assertEqual(dense.counts[2901], 5400)
        self.assertEqual(dense.counts[2313], 12)
        self.assertEqual(dense.spray_rate, 1440)
        self.assertEqual(dense.modules[0].array_lines, 12)
        self.assertEqual(dense.station_flow.feed_ports, 12)
        self.assertEqual(dense.station_flow.hubs[0].warpers, "ils")
        self.assertFalse(dense.modules[0].row.ports)
        self.check_research_export(dense, text)

        # Compaction (--dense and --compact) reduces area and empty space while
        # preserving rate, power, tower heights and station roles.
        balanced = generate_science(**WHITE_1ILS, compact=True)
        for compact_result in (dense, balanced):
            change, = compact_result.compaction
            self.assertTrue(change.changed)
            self.assertLess(change.after.area, change.before.area)
            self.assertLess(change.after.empty, change.before.empty)
            self.assertEqual((compact_result.rate, compact_result.power_kw, compact_result.science),
                             (plain.rate, plain.power_kw, plain.science))
            self.assertEqual(compact_result.modules[0].lab_layers, plain.modules[0].lab_layers)
            self.assertEqual(compact_result.station_flow, plain.station_flow)
        self.check_research_export(balanced, balanced.modules[0].blueprint)

        # Unsprayed uses the same 5,400 labs (no speedup) at 1x lab power;
        # Mk.III multiplies active lab power by 2.5x.
        unsprayed = generate_science(**(WHITE_1ILS | dict(proliferator=0)))
        self.assertEqual((unsprayed.rate, unsprayed.counts[2901]), (86_400, 5400))
        self.assertEqual(unsprayed.science.hash_rate, unsprayed.science.base_hash_rate)
        equipment = MACHINES | AUX_MACHINES
        lab_power_delta = plain.power_kw - sum(equipment[i].kw * n for i, n in plain.counts.items())
        self.assertEqual(lab_power_delta, 5400 * 480 * Fraction(3, 2) + 12 * 90 * 3)

        # spray_target='auto' keeps max matrices/min and prefers +25% extra hashes.
        auto_target = generate_science(**WHITE_1ILS, spray_target="auto")
        self.assertEqual((auto_target.rate, auto_target.science.hash_rate), (86_400, 97_200_000))

        # Self-spray reduces canister consumption to 74 net uses/canister and adds a self-coater.
        self_fed = generate_science(**WHITE_1ILS, self_spray=True)
        self.assertEqual((self_fed.rate, self_fed.spray_rate), (86_400, Fraction(86_400, 74)))
        self.assertEqual(self_fed.counts[2313], 13)
        self.check_research_export(self_fed, self_fed.modules[0].blueprint)

        # Explicit ILS spray uses 11 arms (79,200/min) with 0 requester boxes.
        ils_spray = generate_science(**(WHITE_1ILS | dict(spray_delivery="ils")))
        self.assertEqual((ils_spray.rate, ils_spray.modules[0].array_lines, ils_spray.counts[2107]),
                         (79_200, 11, 0))
        self.check_research_export(ils_spray, ils_spray.modules[0].blueprint)

    def test_research_speed_and_hashes_per_matrix_scaling(self):
        # Default level is 0 before Information Matrix (early/mid), 3 once unlocked (late/all).
        early = generate_science("blue", 60, research="early")
        self.assertEqual(early.science.research_speed, 0)
        self.assertEqual(early.counts[2901], 15)  # 4/min per lab at L0, 900 H/m
        late = generate_science("blue", 240, research="late")
        self.assertEqual(late.science.research_speed, 3)
        self.assertEqual(late.counts[2901], 15)  # 16/min per lab at L3, 900 H/m

        # Level 0 vs Level 3 vs Level 10 at 1-ILS white throughput.
        l0 = generate_science(**(WHITE_1ILS | dict(proliferator=0, research_speed=0)))
        l10 = generate_science(**(WHITE_1ILS | dict(proliferator=0, research_speed=10)))
        self.assertEqual(l0.science.research_speed, 0)
        self.assertEqual(l0.science.base_hash_rate, l0.rate * 900)
        self.assertEqual(l10.rate, 86_400)
        self.assertLess(l10.counts[2901], self.white_plain.counts[2901])
        # 3600 * 11 / 900 = 44 matrices/min per lab -> ceil(7200 / 44) = 164 labs per arm.
        self.assertEqual(l10.counts[2901], 12 * 164)
        self.assertGreaterEqual(l10.counts[2901] * 44, l10.rate)
        self.assertLess((l10.counts[2901] - 12) * 44, l10.rate)

        # Double hashes_per_matrix halves matrices/min/lab -> double labs at fixed rate.
        h1800 = generate_science(rate=3600, hashes_per_matrix=1800)
        self.assertEqual((h1800.science.hashes_per_matrix, h1800.counts[2901]), (1800, 450))
        self.assertEqual(h1800.science.base_hash_rate, 3600 * 1800)
        self.check_research_export(h1800, h1800.modules[0].blueprint)

    def test_colored_matrices_all_counts_pls_belt_only_and_rows(self):
        # Repeatable --matrix and comma-separated --matrix produce identical results.
        _, out_rep, err_rep = _cli("--science", "--matrix", "blue", "--matrix", "red", "--rate", "240")
        _, out_csv, err_csv = _cli("--science", "--matrix", "blue,red", "--rate", "240")
        self.assertEqual((out_rep, err_rep), (out_csv, err_csv))

        # 1..5 colored matrices on 1 ILS with Mk.III spray and auto warpers.
        colors = ("blue", "red", "yellow", "purple", "green")
        for n, expected_arms, expected_rate, expected_boxes in (
            (1, 12, 86_400, 1), (2, 6, 43_200, 1), (3, 4, 28_800, 1),
            (4, 3, 21_600, 1), (5, 2, 14_400, 2),
        ):
            with self.subTest(colors=n):
                r = generate_science(colors[:n], **WHITE_1ILS)
                self.assertEqual(r.science.matrices, COLORED_MATRICES[:n])
                self.assertEqual((r.rate, r.modules[0].array_lines, r.stations),
                                 (expected_rate, expected_arms, 1))
                self.assertEqual(r.counts[2107], expected_boxes)
                self.assertFalse(r.modules[0].row.ports)
                self.assertEqual(r.station_flow.feed_ports, n * expected_arms)
                self.assertEqual(r.station_flow.hubs[0].warpers, "box" if n == 5 else "ils")
                self.check_research_export(r, r.modules[0].blueprint)

        # 5-color 1-ILS --dense compacts cleanly with both spray & warper boxes and 0 exposed inlets.
        five_dense = generate_science(colors, **WHITE_1ILS, compact="dense")
        self.assertTrue(five_dense.compaction[0].changed)
        self.assertLess(five_dense.compaction[0].after.area, five_dense.compaction[0].before.area)
        self.assertEqual((five_dense.rate, five_dense.counts[2107]), (14_400, 2))
        self.assertFalse(five_dense.modules[0].row.ports)
        self.assertCountEqual([b.filter_id for b in five_dense.modules[0].row.buildings if b.item == 2107],
                              [1143, 1210])
        self.check_research_export(five_dense, five_dense.modules[0].blueprint)

        # 5-color PLS uses a 2-PLS standard row (west 3 north + spray, east 2 south).
        pls5 = generate_science(colors, 240, station="pls", proliferator=3)
        self.assertEqual((pls5.stations, pls5.counts[2103], pls5.modules[0].design), (2, 2, "row"))
        self.check_research_export(pls5, pls5.modules[0].blueprint)

        # Belt-only (--station none) for 1 and 5 colors exposes labeled inputs and 0 stations.
        for subset in (("white",), colors):
            bare = generate_science(subset, 240, station="none")
            self.assertEqual((bare.stations, len(bare.modules[0].row.ports)), (0, len(subset)))
            self.check_research_export(bare, bare.modules[0].blueprint)

        # --search rows stays on ordinary 1..40 tower rows (no parallel arrays).
        rows5 = generate_science(colors, **WHITE_1ILS, search="rows")
        self.assertEqual((rows5.modules[0].design, rows5.modules[0].array_lines, rows5.rate), ("row", 0, 7200))
        self.assertEqual(rows5.counts[2107], 2)
        self.check_research_export(rows5, rows5.modules[0].blueprint)

    def test_signed_latitudes_and_pizza_slices(self):
        expanded = []
        original = science_arrays.Candidate.row

        def tracked(candidate):
            expanded.append(candidate.arms)
            return original(candidate)

        with patch.object(science_arrays.Candidate, "row", tracked):
            r40 = generate_science(**WHITE_1ILS, latitude=-40)
            exp40 = list(expanded)
            expanded.clear()
            r60 = generate_science(**WHITE_1ILS, latitude=60)
            exp60 = list(expanded)

        for result, rate, arms, segments in ((r40, 43_200, 6, 160), (r60, 28_800, 4, 100)):
            module, = result.modules
            self.assertEqual((result.rate, module.array_lines, module.segments), (rate, arms, segments))
            self.assertEqual(module.row, lat_layout.fit_centered(module.original_row, result.latitude))
            header, areas, _ = self.check_research_export(result, module.blueprint)
            self.assertEqual(areas[0][3], segments)
        self.assertTrue(exp40)
        self.assertTrue(all(a <= 6 for a in exp40))  # 12-arm white arrays culled without .row()
        self.assertTrue(exp60)
        self.assertTrue(all(a <= 4 for a in exp60))

        # Direct check: all 12-arm white candidates fail may_fit at -40 and fail fit_centered if forced.
        spray = Spray(3, "extra", "box", target="inputs")
        cands = science_arrays.candidates(
            research_recipe(None, 3, 900), MACHINES[2901], MACHINES[2003], MACHINES[2014], "ils",
            spray=spray, upgrades=NO_FOG.upgrades, warpers="auto", centered=True,
        )
        twelve = [c for c in cands if c.arms == 12]
        self.assertTrue(twelve)
        self.assertFalse(any(c.may_fit(latitude(-40)) for c in twelve))
        smallest = min(twelve, key=lambda c: (c.estimate.height, c.count))
        with self.assertRaises(ValueError):
            lat_layout.fit_centered(smallest.row(), latitude(-40))

        # North and south pizza slices: multi-area decode, per-slice & hemisphere/planet rates.
        for side in ("north", "south"):
            with self.subTest(hemisphere=side):
                rc, out, err = _cli(
                    "--science", "--optimize", "throughput", "--pizza", "--hemisphere", side,
                    "--max-stations", "2", "--warpers", "auto", "--proliferator", "3",
                )
                self.assertEqual(rc, 0)
                text, = out.splitlines()
                self.assertIn(f"Pizza: {side}, 20 slices per hemisphere", err)
                self.assertIn("Hemisphere (20 copies):", err)
                self.assertIn("Planet if both hemispheres match (40 copies):", err)
                p = generate_science(
                    optimize="throughput", pizza=True, hemisphere=side,
                    max_stations=2, warpers="auto", proliferator=3,
                )
                self.assertEqual(text, p.combined_blueprint())
                self.assertEqual((p.hemisphere_rate, p.planet_rate), (20 * p.rate, 40 * p.rate))
                self.assertEqual(p.station_flow.delivered, p.rate)
                self.assertEqual(p.station_flow.product_ports, 0)
                header, areas, records = read_slice(text)
                self.assertEqual(len(areas), len(p.pizza.bands))
                self.assertEqual(header[6], 0 if side == "north" else len(areas) - 1)
                self.assertEqual(Counter(l[0] for _, l, _ in records), p.counts)
                labs = [(l[10], t) for _, l, t in records if l[0] in (2901, 2902)]
                self.assertTrue(labs)
                self.assertTrue(all(rec == 0 and params == (2, 0) for rec, params in labs))
                # Zero output sorters across the entire multi-area wedge.
                self.assertFalse(any(
                    l[0] in (2011, 2012, 2013, 2014) and records[l[3]][1][0] in (2901, 2902)
                    for _, l, _ in records
                ))

    def test_combine_budgets_mass_construction_height_and_supply(self):
        # --combine packs repeated science rows into one valid paste.
        rc, out, err = _cli("--science", "--rate", "10000", "--search", "rows", "--warpers", "auto", "--combine")
        self.assertEqual(rc, 0)
        text, = out.splitlines()
        self.assertIn("Paste once", err)
        comb = generate_science(rate=10_000, search="rows", warpers="auto")
        self.assertGreater(comb.modules[0].repeat, 1)
        self.assertEqual(text, comb.combined_blueprint())
        _, _, records = read_slice(text)
        self.assertEqual(Counter(l[0] for _, l, _ in records), comb.counts)
        self.assertTrue(all(l[10] == 0 and t == (2, 0) for _, l, t in records if l[0] == 2901))
        self.assertFalse(any(
            l[0] in (2011, 2012, 2013, 2014) and records[l[3]][1][0] in (2901, 2902)
            for _, l, _ in records
        ))

        # Budget, Mass Construction, max_lab_height, and supply caps are all enforced.
        budgeted = generate_science(optimize="throughput", max_stations=1, budget=1000)
        self.assertLessEqual(budgeted.buildings, 1000)
        self.assertGreater(budgeted.rate, 7200)

        mc3 = generate_science(optimize="throughput", max_stations=1, mass_construction=3)
        self.assertLessEqual(mc3.buildings, 900)
        self.assertGreater(mc3.rate, 7200)

        short = generate_science(rate=240, max_lab_height=5)
        self.assertLessEqual(max(short.modules[0].lab_layers), 5)
        self.check_research_export(short, short.modules[0].blueprint)

        capped = generate_science(optimize="throughput", max_stations=1, supply={6006: 500}, proliferator=3)
        self.assertEqual((capped.rate, capped.plan.imports[6006]), (500, 500))
        self.assertEqual(capped.science.hash_rate, 500 * 900 * Fraction(5, 4))

    def test_validation_errors_reject_invalid_options_with_empty_stdout(self):
        # Production generate() keeps science=None.
        self.assertIsNone(generate("Circuit Board", 60).science)

        invalid_cli = [
            ("--science", "--matrix", "white,blue"),
            ("--science", "--matrix", "Iron Ingot"),
            ("--science", "--matrix", ""),
            ("--science", "--proliferator", "3", "--spray-mode", "speed"),
            ("--science", "--proliferator", "3", "--spray-target", "outputs"),
            ("--science", "Circuit Board"),
            ("--matrix", "blue", "Circuit Board"),
            ("--research-speed", "3", "Circuit Board"),
            ("--hashes-per-matrix", "900", "Circuit Board"),
            ("--science", "--inputs", "raw"),
            ("--science", "--import", "Blue Matrix"),
            ("--science", "--recipe", "Blue Matrix=9"),
            ("--science", "--startup", "manual"),
            ("--science", "--spray-recipe", "9"),
            ("--science", "--list", "items"),
            ("--science", "--export-research"),
            ("--science", "--research-speed", "-1"),
            ("--science", "--research-speed", "1.5"),
            ("--science", "--hashes-per-matrix", "0"),
            ("--science", "--hashes-per-matrix", "-10"),
            ("--science", "--hashes-per-matrix", "NaN"),
            ("--science", "--research", "early", "--lock-tech", "Electromagnetic Matrix"),
        ]
        for args in invalid_cli:
            out, err = StringIO(), StringIO()
            with self.subTest(args=args), redirect_stdout(out), redirect_stderr(err):
                with self.assertRaises(SystemExit) as failure:
                    main(list(args))
                self.assertEqual(failure.exception.code, 2)
                self.assertEqual(out.getvalue(), "")
                self.assertIn("error:", err.getvalue())

        # Python API type/lock errors.
        no_labs = replace(RESEARCH["all"], machines=RESEARCH["all"].machines - {2901, 2902})
        for kwargs in (
            dict(matrices=["white", "blue"]),
            dict(matrices=[]),
            dict(proliferator=3, spray_mode="speed"),
            dict(proliferator=3, spray_target="outputs"),
            dict(research_speed=True),
            dict(research_speed=1.5),
            dict(research_speed=-1),
            dict(hashes_per_matrix=0),
            dict(hashes_per_matrix=False),
            dict(research=no_labs),
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                generate_science(**kwargs)
