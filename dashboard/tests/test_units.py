"""Kilometres or miles, metres or feet, on the screen and spoken."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import units  # noqa: E402


def words(**u):
    units.use({"units": u})
    return [units.far(320), units.far(2400), units.far(43_000), units.say_far(400), units.say_far(1000), units.say_far(2000), units.say_far(43_000), "{:.0f} {}".format(*units.speed(30)),
            "{:.1f} {}".format(*units.speed(5, True)), units.height(250), units.in_text("Continue for 43 kilometers. Then, in 200 meters, turn.")]


if __name__ == "__main__":
    assert words() == ["320 m", "2.4 km", "43 km", "400 metres", "1 kilometre", "2 kilometres", "43 kilometres", "108 km/h", "9.7 kn", "820 ft", "Continue for 43 kilometers. Then, in 200 meters, turn."], words()
    assert words(far="mi", height="m", sea="same") == ["0.2 mi", "1.5 mi", "27 mi", "a quarter mile", "half a mile", "1 mile", "27 miles", "67 mph", "11.2 mph", "250 m",
                                                       "Continue for 27 miles. Then, in 700 feet, turn."], words(far="mi", height="m", sea="same")
    units.use({"units": {"far": "furlong"}})
    assert units.FAR == "km" and units.HEIGHT == "ft" and units.SEA == "nm"
    assert (units.fast(52.4), units.fast(4.46), units.fast(0), units.land(10)) == ("52 km/h", "4.5 km/h", "0 km/h", 10)
    units.use({})
    say = lambda p, sea=False: "{1:g} {2}".format(*units.ruler(p, sea))       # noqa: E731
    assert [say(p) for p in (0.3, 1, 3, 9, 40, 700)] == ["50 m", "100 m", "500 m", "1 km", "5 km", "100 km"], [say(p) for p in (0.3, 1, 3, 9, 40, 700)]
    assert [say(p, True) for p in (0.3, 1.5, 15, 150)] == ["50 m", "0.1 nm", "1 nm", "10 nm"], [say(p, True) for p in (0.3, 1.5, 15, 150)]
    for u in ("km", "mi"):
        units.use({"units": {"far": u}})
        for k in range(200):                        # the numbers never too close or too far apart, at every zoom
            px = 0.05 * 1.07 ** k
            for sea in (False, True):
                assert 83.9 < units.ruler(px, sea)[0] / px < 330 or px > 6000 or px < 0.06, (u, px, sea, units.ruler(px, sea))
    print("units tests: all passed")
