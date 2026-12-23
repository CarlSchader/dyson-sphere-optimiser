"""Wire-level verification of Ray Receiver Critical Photon blueprints."""

from collections import Counter, defaultdict
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
from io import StringIO
from itertools import combinations
from math import cos, dist, hypot, sin, tau
import unittest
from unittest.mock import patch

from dsp import Photons, Polar, RESEARCH, generate, lat_layout, photon_arrays
from dsp.catalog import MACHINES
from dsp.cli import main
from dsp.photons import photon_recipe
from dsp.planet import latitude, scale_x
from dsp.proliferation import Spray
from tests.test_slice_codec import read_slice


ALL = RESEARCH["all"]
ONE_ILS = dict(
    optimize="throughput", station="ils", max_stations=1,
    warpers="auto", proliferator=3, spray_delivery="auto",
)


def _cli(*args):
    out, err = StringIO(), StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = main(list(args))
    return rc, out.getvalue(), err.getvalue()


class PhotonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.array_plain = generate("Critical Photon", **ONE_ILS)
        cls.array_dense = generate("Critical Photon", **ONE_ILS, compact="dense")

    def check_photon_export(self, result, text, *, single_stamp=True):
        """Decode native records and verify receivers, T-merges, lenses, spray and power."""
        self.assertIsInstance(result.photons, Photons)
        module, = result.modules
        photons = result.photons
        header, areas, records = read_slice(text)
        self.assertEqual(Counter(l[0] for _, l, _ in records), module.row.counts)
        if single_stamp:
            totals = Counter({k: v * module.repeat for k, v in module.row.counts.items()})
            self.assertEqual(result.counts, totals)

        lat = result.latitude
        root_y = lat.row - header[2] if lat else 0
        seg = areas[0][3]

        def metric_dist(x1, y1, x2, y2):
            sx = scale_x(root_y + (y1 + y2) / 2, seg) if lat else 1
            return hypot((x1 - x2) * sx, y1 - y2)

        hubs = {p[0]: (l[0], t) for p, l, t in records if l[0] in (2103, 2104)}
        belts = {p[0] for p, l, _ in records if l[0] in (2001, 2002, 2003)}
        cells = {records[i][0][2:5]: i for i in belts}
        self.assertEqual(len(cells), len(belts))
        receivers = {}
        power_nodes = set()
        coated = {}
        distributors = {}
        lens_arms = {}
        belt_transfers = []
        for p, links, params in records:
            i, _, x, y, z, x2, y2, z2, yaw, _ = p
            item, model, out, src, to_slot, from_slot = links[:6]
            if item == 2201:
                power_nodes.add((x, y))
            elif item == 2208:
                self.assertEqual((model, out, src, links[10], links[11], params),
                                 (73, -1, -1, 0, 0, (1208,)))
                receivers[i] = (x, y, yaw)
                power_nodes.add((x, y))
            elif item == 2313:
                self.assertIn(yaw, (90, 270))
                lower = cells[x, y, 0]
                upper = cells[x - 1 if yaw == 90 else x + 1, y, 1]
                self.assertNotIn(lower, coated)
                coated[lower] = upper
            elif item == 2107:
                self.assertEqual((z, from_slot, to_slot), (1.875, 13, 0))
                self.assertEqual(params[:4], (0, 2, 150_000, 1))
                self.assertEqual(records[src][1][0], 2101)
                self.assertEqual(records[src][2][10:40], (links[11],) * 30)
                distributors[src] = links[11]
            elif item in (2011, 2012, 2013, 2014):
                # Ray Receivers have zero sorter slots; all sorters are belt/depot transfers.
                self.assertNotIn(src, receivers)
                self.assertNotIn(out, receivers)
                self.assertIn(out, belts)
                if src in distributors:
                    self.assertEqual(links[11], distributors[src])
                    belt_transfers.append((src, out, links[11]))
                else:
                    self.assertIn(src, belts)
                    self.assertEqual((from_slot, to_slot, params), (-1, -1, (1,)))
                    if links[11] == photons.lens_item:
                        self.assertNotIn(out, lens_arms)
                        lens_arms[out] = src
                    else:
                        belt_transfers.append((src, out, links[11]))

        if single_stamp:
            self.assertEqual(len(receivers) * module.repeat, photons.receivers)
        self.assertTrue(receivers)

        # Every powered building must be covered by a Tesla Tower OR Ray Receiver node.
        for p, links, _ in records:
            item = links[0]
            if item in (2103, 2104, 2011, 2012, 2013, 2014, 2313, 2107):
                x, y, x2, y2 = p[2], p[3], p[5], p[6]
                self.assertTrue(any(max(metric_dist(x, y, u, v), metric_dist(x2, y2, u, v)) <= 8.34
                                    for u, v in power_nodes))
        if single_stamp and power_nodes:
            nodes = list(power_nodes)
            seen_nodes = {nodes[0]}
            queue = [nodes[0]]
            while queue:
                u, v = queue.pop()
                for q in nodes:
                    if q not in seen_nodes and metric_dist(q[0], q[1], u, v) <= 17.88:
                        seen_nodes.add(q)
                        queue.append(q)
            self.assertEqual(seen_nodes, power_nodes)

        # Verify port-0 photon taps and port-1 lens stubs on every Ray Receiver.
        port0_out = defaultdict(list)
        port1_in = defaultdict(list)
        incoming_belts = defaultdict(list)
        for i in belts:
            out, src, to_slot, from_slot = records[i][1][2:6]
            if src in receivers:
                self.assertEqual(from_slot, 0)
                port0_out[src].append(i)
            if out in receivers:
                self.assertEqual(to_slot, 1)
                port1_in[out].append(i)
            if out in belts:
                self.assertIn(to_slot, (1, 2, 3))
                incoming_belts[out].append((i, to_slot))
        for dst, edges in incoming_belts.items():
            slots = [slot for _, slot in edges]
            self.assertEqual(len(slots), len(set(slots)))

        # Walk each receiver's port-0 output to its trunk/station and count per-trunk load.
        spray = module.stage.spray
        spray_item = spray.item if spray else None
        coat_lens = bool(spray and photons.lens_item is not None
                         and spray.coats(module.stage.recipe, photons.lens_item, demand=True))
        coat_photon = bool(spray and spray.coats(module.stage.recipe, 1208, demand=False))

        def follow_to_sink(start):
            path, seen = [], set()
            i = start
            while i in belts:
                self.assertNotIn(i, seen)
                seen.add(i)
                path.append(i)
                i = records[i][1][2]
            return path, i

        photon_belt_cap = 60 * module.belt.speed  # photons leave port 0 unstacked (1-high)
        trunk_receivers = Counter()
        for rr in receivers:
            tap, = port0_out[rr]
            path, sink = follow_to_sink(tap)
            if result.station != "none":
                self.assertIn(sink, hubs)
                port = records[path[-1]][1][4]
                _, params = hubs[sink]
                self.assertEqual(params[192 + 4 * port:194 + 4 * port], (2, 0))
                self.assertIn((1208, 1), [(params[k], params[k + 1]) for k in range(0, 30, 6)])
                trunk_key = (sink, port)
            else:
                self.assertEqual(sink, -1)
                self.assertEqual(records[path[-1]][2], (1208, 0))
                trunk_key = path[-1]
            self.assertEqual(sum(node in coated for node in path), int(coat_photon))
            trunk_receivers[trunk_key] += 1
        for count in trunk_receivers.values():
            self.assertLessEqual(count * photons.rate_per_receiver, photon_belt_cap)

        # Verify port-1 lens stubs + belt-to-belt filtered sorters back to lens source.
        main_pred = {dst: [i for i, slot in edges if slot == 1] for dst, edges in incoming_belts.items()}
        if photons.lens_item is None:
            self.assertFalse(port1_in)
            self.assertFalse(lens_arms)
        else:
            for rr in receivers:
                tail, = port1_in[rr]
                preds = main_pred.get(tail, [])
                self.assertEqual(len(preds), 1)
                stub_head = preds[0]
                self.assertIn(stub_head, lens_arms)
                pickup = lens_arms[stub_head]
                # Walk backwards along the lens trunk to its source.
                trunk, seen = [], set()
                i = pickup
                while i in belts:
                    self.assertNotIn(i, seen)
                    seen.add(i)
                    trunk.append(i)
                    ps = main_pred.get(i, [])
                    self.assertLessEqual(len(ps), 1)
                    if not ps:
                        break
                    i = ps[0]
                first = trunk[-1]
                src = records[first][1][3]
                if result.station != "none":
                    self.assertIn(src, hubs)
                    port = records[first][1][5]
                    _, params = hubs[src]
                    direction, slot = params[192 + 4 * port:194 + 4 * port]
                    self.assertEqual((direction, params[6 * (slot - 1)]), (1, photons.lens_item))
                else:
                    self.assertEqual((src, records[first][2]), (-1, (photons.lens_item, 0)))
                self.assertEqual(sum(node in coated for node in trunk), int(coat_lens))

        # Verify elevated spray belt feeds every coater's upper socket.
        if coated:
            spray_nodes = set()
            self_coaters = []
            return_starts = {out for _, out, tag in belt_transfers if tag == spray_item}
            for i in belts:
                if records[i][2] == (spray_item, 0) or i in return_starts:
                    path, _ = follow_to_sink(i)
                    spray_nodes.update(path)
            for node in spray_nodes:
                if node in coated:
                    self_coaters.append(node)
            self.assertEqual(len(self_coaters), int(bool(spray and spray.self_spray)))
            self.assertLessEqual(set(coated.values()), spray_nodes)
        else:
            self.assertFalse(spray and (coat_lens or coat_photon))

        if result.station != "none":
            self.assertEqual(result.station_flow.returned, result.rate)
            self.assertGreater(result.station_flow.product_ports, 0)
        return header, areas, records

    def check_polar_export(self, result, text):
        """Decode multi-area polar rings and verify exact 3D spherical clearances."""
        self.assertIsInstance(result.polar, Polar)
        self.assertIsInstance(result.photons, Photons)
        spec = result.polar
        header, areas, records = read_slice(text)
        north = spec.hemisphere == "north"
        self.assertEqual(len(areas), len(spec.bands))
        root = 0 if north else len(areas) - 1
        self.assertEqual((header[3], header[6]), (root, root))
        self.assertEqual((header[1], header[2]), (0, 0 if north else areas[root][7] - 1))
        self.assertEqual(Counter(l[0] for _, l, _ in records), result.counts)

        # Verify native area segments, dimensions, and tropic parent offsets.
        expected_bands = spec.bands if north else tuple(reversed(spec.bands))
        for i, (area, band) in enumerate(zip(areas, expected_bands, strict=True)):
            idx, parent, tropic, segments, ox, oy, w, h = area
            self.assertEqual((idx, tropic, segments, ox, w, h),
                             (i, 0, band.segments, 0, band.cells, band.height))
            if i == root:
                self.assertEqual((parent, oy), (-1, 0))
            elif i > root:
                self.assertEqual((parent, oy), (i - 1, areas[i - 1][7]))
            else:
                self.assertEqual((parent, oy), (i + 1, -h))

        # Verify strict bounds (zero wrap-around belts!) and collect 3D coordinates.
        belts = {p[0] for p, l, _ in records if l[0] in (2001, 2002, 2003)}
        rr_ids, rr_xyz, hub_xyz = set(), [], []
        port0_out, port1_in = Counter(), Counter()
        band_origins = {i: b.min_row for i, b in enumerate(expected_bands)}
        for p, links, params in records:
            i, area_idx, x, y, _, x2, y2, _, _, _ = p
            area = areas[area_idx]
            self.assertTrue(0 <= x <= area[6] - 1 and 0 <= y <= area[7] - 1)
            self.assertTrue(0 <= x2 <= area[6] - 1 and 0 <= y2 <= area[7] - 1)
            item = links[0]
            if item in (2001, 2002, 2003):
                if links[2] in belts:
                    nxt = records[links[2]][0]
                    self.assertEqual(nxt[1], area_idx)  # no belt crosses a tropic
                    self.assertLess(hypot(x - nxt[2], y - nxt[3]), 1.5)  # no wrap-around segment
                if links[3] >= 0 and records[links[3]][1][0] == 2208:
                    self.assertEqual(links[5], 0)
                    port0_out[links[3]] += 1
                if links[2] >= 0 and records[links[2]][1][0] == 2208:
                    self.assertEqual(links[4], 1)
                    port1_in[links[2]] += 1
            if item in (2208, 2103, 2104):
                phi = tau * (band_origins[area_idx] + y) / 1000
                theta = tau * x / area[6]
                xyz = (200 * cos(phi) * cos(theta), 200 * cos(phi) * sin(theta), 200 * sin(phi))
                if item == 2208:
                    self.assertEqual((links[1], links[10], params), (73, 0, (1208,)))
                    rr_ids.add(i)
                    rr_xyz.append(xyz)
                else:
                    hub_xyz.append((item, xyz))
        self.assertEqual(len(rr_xyz), result.photons.receivers)
        self.assertEqual(len(hub_xyz), result.stations)
        self.assertEqual(port0_out, dict.fromkeys(rr_ids, 1))
        expected_in = dict.fromkeys(rr_ids, 1) if result.photons.lens_item is not None else {}
        self.assertEqual(port1_in, expected_in)

        # Exact 3D spherical chord clearances across ALL pairs (incl. wrap-around & cross-band).
        for a, b in combinations(rr_xyz, 2):
            self.assertGreaterEqual(dist(a, b), 9.40)
        for (ka, a), (kb, b) in combinations(hub_xyz, 2):
            self.assertGreaterEqual(dist(a, b), 29.0 if 2104 in (ka, kb) else 15.0)
        return header, areas, records

    def test_lens_modes_spray_targets_self_spray_and_station_types(self):
        # Auto resolves to graviton (12/min, 240 MW, 0.1 lenses/min per receiver).
        auto = generate("Critical Photon", 120)
        self.assertEqual(auto.photons, Photons("graviton", 1209, 10, Fraction(12), Fraction(240),
                                               Fraction(2400), Fraction(1)))
        self.assertEqual(auto.power_kw, 60 + 10 * 144)  # 0 kW for all 10 Ray Receivers
        self.check_photon_export(auto, auto.modules[0].blueprint)

        # Graviton + Mk.III doubles photon rate & Dyson MW; lens rate stays 0.1/min per receiver!
        grav_mk3 = generate("Critical Photon", 240, lenses="graviton", proliferator=3)
        self.assertEqual(grav_mk3.photons, Photons("graviton", 1209, 10, Fraction(24), Fraction(480),
                                                   Fraction(4800), Fraction(1)))
        self.assertEqual(grav_mk3.spray_rate, Fraction(241, 60))  # (1 lens + 240 photons) / 60
        self.check_photon_export(grav_mk3, grav_mk3.modules[0].blueprint)

        # Dark Fog Lens: 24/min plain (480 MW), 48/min with Mk.III (960 MW), still 0.1 lenses/min.
        df_plain = generate("Critical Photon", 240, lenses="dark-fog")
        self.assertEqual(df_plain.photons, Photons("dark-fog", 1211, 10, Fraction(24), Fraction(480),
                                                   Fraction(4800), Fraction(1)))
        df_mk3 = generate("Critical Photon", 240, lenses="dark-fog", proliferator=3)
        self.assertEqual(df_mk3.photons, Photons("dark-fog", 1211, 5, Fraction(48), Fraction(960),
                                                 Fraction(4800), Fraction(1, 2)))
        self.check_photon_export(df_mk3, df_mk3.modules[0].blueprint)

        # Lens-free: 6/min, 120 MW, 0 lenses, 0 kW receivers -> 60 kW total for 1 ILS!
        plain = generate("Critical Photon", 60, lenses="none")
        self.assertEqual(plain.photons, Photons("none", None, 10, Fraction(6), Fraction(120),
                                                Fraction(1200), Fraction(0)))
        self.assertEqual(plain.power_kw, 60)
        self.check_photon_export(plain, plain.modules[0].blueprint)

        # Spray targets: inputs-only boosts receivers; outputs-only coats 1-high photons without boost.
        in_only = generate("Critical Photon", 240, lenses="graviton", proliferator=3, spray_target="inputs")
        out_only = generate("Critical Photon", 120, lenses="graviton", proliferator=3, spray_target="outputs")
        self.assertEqual((in_only.photons.rate_per_receiver, in_only.counts[2313], in_only.spray_rate),
                         (24, 1, Fraction(1, 60)))
        self.assertEqual((out_only.photons.rate_per_receiver, out_only.counts[2313], out_only.spray_rate),
                         (12, 1, 2))
        # Output coater sees unstacked 1-high photons (90 kW, not 360 kW); receiver draws 0 kW.
        self.assertEqual(out_only.power_kw, 60 + 10 * 144 + 90)
        self.check_photon_export(in_only, in_only.modules[0].blueprint)
        self.check_photon_export(out_only, out_only.modules[0].blueprint)

        # Self-spray uses 74 net sprays/canister and adds a self-coater.
        self_fed = generate("Critical Photon", 240, lenses="graviton", proliferator=3, self_spray=True)
        self.assertEqual((self_fed.counts[2313], self_fed.spray_rate), (3, Fraction(241, 74)))
        self.check_photon_export(self_fed, self_fed.modules[0].blueprint)

        # PLS, belt-only (--station none), and explicit --search rows.
        pls = generate("Critical Photon", 120, station="pls", proliferator=3)
        self.assertEqual((pls.counts[2103], pls.counts[2104]), (1, 0))
        self.check_photon_export(pls, pls.modules[0].blueprint)

        # Check belt-only both with repeat>1 (building optimum) and single row (footprint).
        bare = generate("Critical Photon", 60, station="none", lenses="graviton")
        self.assertEqual((bare.stations, len(bare.modules[0].row.ports)), (0, 2))
        self.check_photon_export(bare, bare.modules[0].blueprint)
        bare_row = generate("Critical Photon", 60, station="none", lenses="graviton", optimize="footprint")
        self.assertEqual((bare_row.modules[0].repeat, bare_row.photons.receivers), (1, 5))
        self.check_photon_export(bare_row, bare_row.modules[0].blueprint)

        rows = generate("Critical Photon", **ONE_ILS, search="rows")
        self.assertEqual((rows.modules[0].design, rows.modules[0].array_lines), ("row", 0))
        self.check_photon_export(rows, rows.modules[0].blueprint)

    def test_parallel_arrays_compaction_combine_and_caps(self):
        args = ["Critical Photon", "--optimize", "throughput", "--station", "ils", "--max-stations", "1",
                "--proliferator", "3", "--warpers", "auto", "--dense"]
        rc, out, err = _cli(*args)
        self.assertEqual(rc, 0)
        text, = out.splitlines()
        dense = self.array_dense
        plain = self.array_plain
        self.assertEqual(text, dense.modules[0].blueprint)
        self.assertIn("Critical Photon 12960/min", err)
        self.assertIn("540 x Ray Receiver (24/min each)", err)
        self.assertIn("259200 MW received", err)
        self.assertIn("Ray Transmission Efficiency < 100%", err)
        self.assertNotIn("belt input (", err)

        self.assertEqual((dense.rate, dense.photons.receivers, dense.photons.dyson_mw), (12_960, 540, 259_200))
        self.assertEqual((dense.photons.lens_rate, dense.modules[0].array_lines), (54, 10))
        self.assertEqual(dense.station_flow.hubs[0].warpers, "ils")
        self.check_photon_export(dense, text)

        balanced = generate("Critical Photon", **ONE_ILS, compact=True)
        for compact_res in (dense, balanced):
            change, = compact_res.compaction
            self.assertTrue(change.changed)
            self.assertLess(change.after.area, change.before.area)
            self.assertEqual((compact_res.rate, compact_res.photons, compact_res.power_kw),
                             (plain.rate, plain.photons, plain.power_kw))
            self.assertEqual(compact_res.station_flow, plain.station_flow)
        self.check_photon_export(balanced, balanced.modules[0].blueprint)

        # Dark Fog Mk.III saturates 10 unstacked 1,800/min belts -> 18,000/min; none draws 60 kW grid.
        df_max = generate("Critical Photon", **ONE_ILS, lenses="dark-fog")
        self.assertEqual((df_max.rate, df_max.station_flow.product_ports), (18_000, 10))
        none_max = generate("Critical Photon", **(ONE_ILS | dict(proliferator=0, lenses="none")))
        self.assertEqual((none_max.rate, none_max.power_kw, none_max.photons.lens_rate), (3420, 60, 0))
        self.check_photon_export(none_max, none_max.modules[0].blueprint)

        # --combine packs repeated rows cleanly.
        comb = generate("Critical Photon", 2400, search="rows", warpers="auto", proliferator=3)
        self.assertGreater(comb.modules[0].repeat, 1)
        comb_text = comb.combined_blueprint()
        self.assertTrue(comb_text.startswith("BLUEPRINT:"))
        _, _, records = read_slice(comb_text)
        self.assertEqual(Counter(l[0] for _, l, _ in records), comb.counts)

        # Budget, Mass Construction, and lens/spray supply caps.
        budgeted = generate("Critical Photon", **ONE_ILS, budget=1000)
        self.assertLessEqual(budgeted.buildings, 1000)
        mc3 = generate("Critical Photon", **ONE_ILS, mass_construction=3)
        self.assertLessEqual(mc3.buildings, 900)
        lens_cap = generate("Critical Photon", **ONE_ILS, supply={"Graviton Lens": 2})
        self.assertEqual((lens_cap.rate, lens_cap.photons.lens_rate), (480, 2))
        spray_cap = generate("Critical Photon", **ONE_ILS, supply={"Proliferator Mk.III": 10})
        self.assertLessEqual(spray_cap.spray_rate, 10)
        self.assertGreater(spray_cap.rate, 0)

    def test_signed_latitudes_screening_and_pizza_wedges(self):
        expanded = []
        original = photon_arrays.Candidate.row

        def tracked(candidate):
            expanded.append(candidate.arms)
            return original(candidate)

        with patch.object(photon_arrays.Candidate, "row", tracked):
            r40 = generate("Critical Photon", **ONE_ILS, latitude=40)
            exp40 = list(expanded)
            expanded.clear()
            r60 = generate("Critical Photon", **ONE_ILS, latitude=-60)
            exp60 = list(expanded)

        for result, rate, arms, segments in ((r40, 3840, 4, 160), (r60, 1200, 1, 100)):
            module, = result.modules
            self.assertEqual((result.rate, module.array_lines, module.segments), (rate, arms, segments))
            self.assertEqual(module.row, lat_layout.fit_centered(module.original_row, result.latitude))
            _, areas, _ = self.check_photon_export(result, module.blueprint)
            self.assertEqual(areas[0][3], segments)
        self.assertTrue(exp40)
        self.assertTrue(all(a <= 4 for a in exp40))  # 10-arm equatorial arrays culled without .row()
        self.assertTrue(exp60)
        self.assertEqual(set(exp60), {1})

        # Direct proof: 10-arm candidates fail may_fit at -60 and raise under fit_centered if forced.
        spray = Spray(3, "speed", "box", target="both")
        cands = photon_arrays.candidates(
            photon_recipe("graviton", spray), MACHINES[2003], MACHINES[2014], "ils",
            lenses="graviton", spray=spray, upgrades=ALL.upgrades, warpers="auto", centered=True,
        )
        ten = [c for c in cands if c.arms == 10]
        self.assertTrue(ten)
        self.assertFalse(any(c.may_fit(latitude(-60)) for c in ten))
        smallest = min(ten, key=lambda c: (c.estimate.height, c.count))
        with self.assertRaises(ValueError):
            lat_layout.fit_centered(smallest.row(), latitude(-60))

        # High latitudes: 68° (Band 4, 80 seg) & 73° (Band 5, 60 seg) succeed; 70° sits on tropic edge.
        r68 = generate("Critical Photon", **ONE_ILS, latitude=68)
        self.assertEqual((r68.rate, r68.latitude.segments), (456, 80))
        self.check_photon_export(r68, r68.modules[0].blueprint)
        r73 = generate("Critical Photon", 120, latitude=73)
        self.assertEqual((r73.rate, r73.latitude.segments), (120, 60))
        self.check_photon_export(r73, r73.modules[0].blueprint)
        with self.assertRaisesRegex(ValueError, "band boundary"):
            generate("Critical Photon", **ONE_ILS, latitude=70)

        # North & South pizza wedges: multi-area decode, per-slice & hemisphere/planet totals.
        for side in ("north", "south"):
            with self.subTest(hemisphere=side):
                p = generate("Critical Photon", optimize="throughput", pizza=True, hemisphere=side,
                             max_stations=2, warpers="auto", proliferator=3)
                self.assertEqual((p.hemisphere_rate, p.planet_rate), (20 * p.rate, 40 * p.rate))
                self.assertEqual(p.station_flow.returned, p.rate)
                header, areas, records = read_slice(p.combined_blueprint())
                self.assertEqual(len(areas), len(p.pizza.bands))
                self.assertEqual(header[6], 0 if side == "north" else len(areas) - 1)
                self.assertEqual(Counter(l[0] for _, l, _ in records), p.counts)
                self.assertTrue(all(l[1] == 73 and l[10] == 0 and t == (1208,)
                                    for _, l, t in records if l[0] == 2208))

    def test_polar_concentric_rings_north_south_and_trimming(self):
        # 4-ring throughput on both North and South poles.
        for side, cursor_row in (("north", 181), ("south", -181)):
            with self.subTest(hemisphere=side):
                rc, out, err = _cli(
                    "Critical Photon", "--optimize", "throughput", "--polar", "--hemisphere", side,
                    "--proliferator", "3", "--warpers", "auto",
                )
                self.assertEqual(rc, 0)
                text, = out.splitlines()
                self.assertIn(f"Polar cap: {side}, 4 concentric rings", err)
                self.assertIn(f"row {cursor_row:+d}", err)
                p = generate("Critical Photon", optimize="throughput", polar=True, hemisphere=side,
                             proliferator=3, warpers="auto")
                self.assertEqual(text, p.combined_blueprint())
                self.assertEqual((p.rate, p.photons.receivers, p.stations), (2928, 122, 4))
                self.assertEqual(p.photons.dyson_mw, 58_560)
                self.assertEqual(p.photons.lens_rate, Fraction(61, 5))
                self.assertEqual([b.segments for b in p.polar.bands], [80, 60, 40, 32])
                self.check_polar_export(p, text)

        # Small fixed rate trims equatorward rings and hugs Band 7 near the pole.
        small = generate("Critical Photon", 120, polar=True, hemisphere="south", warpers="auto")
        self.assertEqual([b.segments for b in small.polar.bands], [32])
        self.assertEqual((small.polar.cursor_row, small.photons.receivers, small.stations), (-221, 10, 1))
        self.check_polar_export(small, small.combined_blueprint())

        # Dark Fog Mk.III (5,856/min), lens-free (756/min, 240 kW grid), self-spray, and PLS polar.
        df_polar = generate("Critical Photon", optimize="throughput", polar=True, lenses="dark-fog",
                            proliferator=3, warpers="auto")
        self.assertEqual((df_polar.rate, df_polar.photons.receivers, df_polar.photons.dyson_mw),
                         (5856, 122, 117_120))
        self.check_polar_export(df_polar, df_polar.combined_blueprint())

        none_polar = generate("Critical Photon", optimize="throughput", polar=True, lenses="none",
                              warpers="auto")
        self.assertEqual((none_polar.rate, none_polar.photons.receivers, none_polar.power_kw),
                         (756, 126, 240))
        self.check_polar_export(none_polar, none_polar.combined_blueprint())

        self_polar = generate("Critical Photon", 240, polar=True, proliferator=3, self_spray=True,
                              warpers="auto")
        self.assertGreater(self_polar.counts[2313], 0)
        self.check_polar_export(self_polar, self_polar.combined_blueprint())

        pls_polar = generate("Critical Photon", 240, polar=True, station="pls", proliferator=3)
        self.assertEqual((pls_polar.counts[2103], pls_polar.counts[2104]), (1, 0))
        self.check_polar_export(pls_polar, pls_polar.combined_blueprint())

    def test_validation_errors_and_antimatter_raw_unchanged(self):
        # Downstream Antimatter --inputs raw STILL imports Critical Photons externally!
        anti = generate("Antimatter", 60, inputs="raw")
        self.assertIsNone(anti.photons)
        self.assertIsNone(anti.polar)
        self.assertEqual(anti.plan.imports, {1208: 60})

        invalid_cli = [
            ("Circuit Board", "--lenses", "graviton"),
            ("Circuit Board", "--polar"),
            ("Critical Photon", "--inputs", "raw"),
            ("Critical Photon", "--import", "Graviton Lens"),
            ("Critical Photon", "--recipe", "Critical Photon=74"),
            ("Critical Photon", "--startup", "manual"),
            ("Critical Photon", "--proliferator", "3", "--spray-mode", "extra"),
            ("Critical Photon", "--lenses", "none", "--proliferator", "3", "--spray-target", "inputs"),
            ("Critical Photon", "--polar", "--latitude", "40"),
            ("Critical Photon", "--polar", "--pizza"),
            ("Critical Photon", "--polar", "--slices", "20"),
            ("Critical Photon", "--polar", "--compact"),
            ("Critical Photon", "--polar", "--dense"),
            ("Critical Photon", "--polar", "--proliferator", "3", "--spray-delivery", "belt"),
            ("Critical Photon", "--polar", "--warpers", "belt"),
            ("Critical Photon", "--research", "early"),
            ("Critical Photon", "--research", "late", "--lenses", "dark-fog"),
            ("--polar", "--list", "items"),
            ("--polar", "--export-research"),
            ("--polar", "--science"),
        ]
        for args in invalid_cli:
            out, err = StringIO(), StringIO()
            with self.subTest(args=args), redirect_stdout(out), redirect_stderr(err):
                with self.assertRaises(SystemExit) as failure:
                    main(list(args))
                self.assertEqual(failure.exception.code, 2)
                self.assertEqual(out.getvalue(), "")
                self.assertIn("error:", err.getvalue())

        # Python API rejections.
        for product, kwargs in (
            ("Circuit Board", dict(lenses="graviton")),
            ("Circuit Board", dict(polar=True)),
            ("Critical Photon", dict(lenses="bad")),
            ("Critical Photon", dict(polar=1)),
            ("Critical Photon", dict(polar=True, station="none")),
            ("Critical Photon", dict(proliferator=3, spray_mode="extra")),
            ("Critical Photon", dict(lenses="none", proliferator=3, spray_target="inputs")),
            ("Critical Photon", dict(research="early")),
            ("Critical Photon", dict(research="late", lenses="dark-fog")),
        ):
            with self.subTest(product=product, kwargs=kwargs), self.assertRaises(ValueError):
                generate(product, **kwargs)
