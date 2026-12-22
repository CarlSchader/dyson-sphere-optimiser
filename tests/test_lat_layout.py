import unittest
from collections import Counter
from dataclasses import fields, replace
from fractions import Fraction
from math import cos, dist, sin, tau

from dsp import lat_layout
from dsp.catalog import MACHINES, RECIPES
from dsp.chain import Stage
from dsp.codec import Building, bounds
from dsp.layout import row
from dsp.planet import latitude, pizza_spec, scale_x
from dsp.proliferation import Spray
from dsp.refinery import candidates as refinery_candidates
from dsp.upgrades import Upgrades


def stamp(recipe=50, machine=2303, station='ils', count=1, **kwargs):
    return row(RECIPES[recipe], MACHINES[machine], MACHINES[2003], MACHINES[2014],
               station, count, **kwargs)


def graph(layout):
    poses = {'x', 'y', 'x2', 'y2', 'yaw', 'yaw2'}
    return [tuple(getattr(b, f.name) for f in fields(Building) if f.name not in poses)
            for b in layout.buildings]


def world(lon, lat):
    return cos(lat) * sin(lon), sin(lat), cos(lat) * cos(lon)


def cursor_origin(layout, target):
    _, y, _, h = bounds(layout.buildings)
    return target.row - y - h // 2


class LatitudeLayoutTests(unittest.TestCase):
    def test_rigid_machine_sockets_and_both_port_nodes_in_true_metric(self):
        pristine = stamp()
        frozen = [replace(b) for b in pristine.buildings]
        for degrees in (31, 40, 45, -31, -40, -45, 60, -60):
            target = latitude(degrees)
            fitted = lat_layout.fit_centered(pristine, target)
            origin = cursor_origin(fitted, target)
            self.assertEqual(graph(fitted), graph(pristine))
            self.assertEqual(pristine.buildings, frozen)
            self.assertFalse(any(p is q for p, q in zip(pristine.buildings, fitted.buildings)))
            self.assertEqual(pristine.ports, fitted.ports)

            def check_rigid(owner, before, after):
                # Read the new centre-to-contact vector in the owner's
                # own east/north/up basis. It must equal the old equatorial
                # vector without calibrating against fit()'s own helper.
                phi = (origin + owner.y) * tau / 1000
                p = world((after[0] - owner.x) * tau / target.cells, (origin + after[1]) * tau / 1000)
                local = p[0], p[1] * cos(phi) - p[2] * sin(phi), p[1] * sin(phi) + p[2] * cos(phi)
                equator = world((before[0] - owner.x) * tau / 1000, (before[1] - owner.y) * tau / 1000)
                self.assertLess(dist(local, equator), 1e-12)

            mouths = set()
            for i, b in enumerate(frozen):
                n = fitted.buildings[i]
                if b.item == 2014:
                    if frozen[b.input].item == 2303:
                        check_rigid(frozen[b.input], (b.x, b.y), (n.x, n.y))
                    if frozen[b.output].item == 2303:
                        check_rigid(frozen[b.output], (b.x2, b.y2), (n.x2, n.y2))
                if b.item != 2003:
                    continue
                if b.input >= 0 and frozen[b.input].item == 2104:
                    mouths.update((i, b.output))
                elif b.output >= 0 and frozen[b.output].item == 2104:
                    mouths.update((i, next(j for j, p in enumerate(frozen) if p.output == i)))
            self.assertEqual(len(mouths), 6)
            for idx in mouths:
                a, b = frozen[idx], fitted.buildings[idx]
                check_rigid(frozen[0], (a.x, a.y), (b.x, b.y))
            # One east-west mouth contracts in wide cells and expands in narrow cells.
            first = min(mouths)
            dx = fitted.buildings[first].x - frozen[first].x
            scale = scale_x(origin + frozen[0].y, target.segments)
            if abs(scale - 1) > .02:
                self.assertEqual(dx < 0, scale > 1)

    def test_each_ring_signed_origin_rotations_and_tight_bounds(self):
        r = stamp()
        self.assertEqual(lat_layout.rotate(lat_layout.rotate(r), 3).width, r.width)
        for side in ('north', 'south'):
            for band in pizza_spec(20, side).bands:
                for turns in range(4):
                    rotated = lat_layout.rotate(r, turns)
                    anchor = rotated.buildings[0]
                    origin = (band.min_row + band.max_row) // 2 - anchor.y
                    fitted, (l, b, end, t) = lat_layout.fit_bounds(rotated, band, origin)
                    self.assertEqual(graph(fitted), graph(r))
                    self.assertLess(end - l, fitted.width)  # no padding to pitch
                    self.assertLess(t - b, fitted.height)
                    self.assertLessEqual(band.min_row, origin + b)
                    self.assertLessEqual(origin + t - 1, band.max_row)
                    for p in fitted.buildings:
                        self.assertTrue(l <= p.x < end and b <= p.y < t)
                        if p.x2 is not None:
                            self.assertTrue(l <= p.x2 < end and b <= p.y2 < t)
                    self.assertEqual((anchor.x, anchor.y), (fitted.buildings[0].x, fitted.buildings[0].y))

    def test_power_relocation_rejection_and_unchanged_caps(self):
        r = stamp()
        narrow = lat_layout.fit_centered(r, latitude(45))
        def sites(layout):
            return [(b.x, b.y) for b in layout.buildings if b.item == 2201]
        self.assertEqual(len(sites(narrow)), len(sites(r)))
        self.assertNotEqual(sites(narrow), sites(r))
        spray = Spray(3, 'speed', 'box', False, target='both')
        for rid, mid in ((1, 2302), (9, 2901), (32, 2309), (74, 2310)):
            original = stamp(rid, mid, count=2, spray=spray, upgrades=Upgrades(6, 3, 6))
            with self.subTest(recipe=rid):
                corrected = lat_layout.fit_centered(original, latitude(40))
                self.assertEqual(graph(original), graph(corrected))
                self.assertEqual(Counter(b.item for b in corrected.buildings), original.counts)
        bad = replace(r, buildings=[replace(p, x=p.x + 12) if p.item == 2201 else p for p in r.buildings])
        with self.assertRaisesRegex(ValueError, 'power coverage'):
            lat_layout.fit_centered(bad, latitude(40))
        with self.assertRaisesRegex(ValueError, 'sorter reach'):
            lat_layout.fit_centered(lat_layout.rotate(stamp(32, 2309, count=5)), latitude(38))

    def test_splitter_feedback_and_stacked_lab_links(self):
        u = Upgrades(6, 3, 6)
        c = next(c for c in refinery_candidates(Stage(RECIPES[58], Fraction(1)), MACHINES[2308],
                 MACHINES[2003], MACHINES[2014], 'ils', upgrades=u, multi=True, startup='station')
                 if c.arms == 1 and c.count == 3)
        feedback = c.row()
        self.assertEqual(feedback.counts[2020], 2)
        stack = stamp(9, 2901, count=2, lab_layers=(3, 2), upgrades=u)
        self.assertEqual(stack.counts[2901], 5)
        target = latitude(-40)
        fitted_stack = lat_layout.fit_centered(stack, target)
        fitted_loop = lat_layout.fit_centered(feedback, target)
        for original, fitted in ((stack, fitted_stack), (feedback, fitted_loop)):
            self.assertEqual(graph(fitted), graph(original))
            self.assertEqual(fitted.capacity, original.capacity)
        mouths = [i for i, b in enumerate(feedback.buildings) if b.item == 2003 and b.input >= 0
                  and feedback.buildings[b.input].item == 2020]
        self.assertTrue(any(abs(fitted_loop.buildings[i].x - feedback.buildings[i].x) > .001 for i in mouths))
        for b in fitted_stack.buildings:
            if b.item == 2901 and b.z > 0:
                below = fitted_stack.buildings[b.input]
                self.assertEqual((below.x, below.y, below.z + 3), (b.x, b.y, b.z))

    def test_station_clearance_wrap_cross_ring_and_repeat(self):
        # In the 100-segment ring the final 25 cells of a 20th wedge can
        # be too narrow for another ILS. Opposite edges share a meridian.
        for sign in (1, -1):
            for y, expected in ((173, True), (174, False)):
                hub = (2104, 0, sign * y, 100)
                self.assertEqual(lat_layout.hubs_clear(hub, (2104, 25, sign * y, 100)), expected)
                self.assertEqual(lat_layout.hubs_clear(hub, (2104, 475, sign * y, 100)), expected)
                self.assertTrue(lat_layout.hubs_clear((2103, *hub[1:]), (2103, 25, sign * y, 100)))
        # Cell 80/800 and 60/600 are the same meridian, not 20 cells apart.
        self.assertFalse(lat_layout.hubs_clear((2103, 80, 129, 160), (2103, 60, 131, 120)))
        r = replace(stamp(), width=15)
        t = latitude(45)
        fitted = lat_layout.fit_centered(r, t)
        h = fitted.buildings[0]
        y = cursor_origin(fitted, t) + h.y
        a = (2104, h.x, y, t.segments)
        self.assertGreater(fitted.width, r.width)
        self.assertTrue(lat_layout.hubs_clear(a, (2104, h.x + fitted.width, y, t.segments)))
        self.assertFalse(lat_layout.hubs_clear(a, (2104, h.x + fitted.width - 1, y, t.segments)))

    def test_boundary_scope_and_belt_hooks(self):
        r = stamp(station='none')
        self.assertTrue(r.ports)
        fitted = lat_layout.fit_centered(r, latitude(-40))
        self.assertEqual(fitted.ports, r.ports)
        self.assertEqual(graph(r), graph(fitted))
        with self.assertRaisesRegex(ValueError, 'exposed'):
            lat_layout.rotate(r)
        for edge in (28.8, -46.8, 55.8):
            with self.assertRaisesRegex(ValueError, 'band boundary'):
                lat_layout.fit_centered(stamp(), latitude(edge))
            self.assertFalse(lat_layout.may_fit_centered(stamp(), latitude(edge)))
        band = pizza_spec(20, 'south').bands[1]
        with self.assertRaisesRegex(ValueError, 'integer grid row'):
            lat_layout.fit_bounds(stamp(), band, -110.5)


if __name__ == '__main__':
    unittest.main()
