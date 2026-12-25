"""Single-start synthetic thread pair. All lengths in mm, turn sign about +Z."""

import math
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from ..isolation import ENV, kernel
from ..program import number
from ..strict import key, loads
from . import attachment, critic, recipes

MEMBERS = ("bolt", "nut")
POSES = ("installed", "partial", "free")


@dataclass(frozen=True)
class Pair:
    length: float = 24
    head: float = 4
    flats: float = 10
    shank: float = 3
    nut: float = 5
    projection: float = 1.8
    pitch: float = 1
    turns: int = 8
    hand: int = 1
    depth: float = 0.40
    relief: float = 0.10

    def __post_init__(self):
        for name, value in asdict(self).items():
            if name != "hand" and not 0.01 <= number(value) <= 100:
                raise ValueError("invalid thread dimension")
        if (
            type(self.hand) is not int
            or self.hand not in (-1, 1)
            or type(self.turns) is not int
            or not 4 <= self.turns <= 12
            or not 0.7 <= self.pitch <= 2
            or not 2 <= self.shank <= 6
            or not 0.25 <= self.depth / self.pitch <= 0.5
            or not 0.06 <= self.relief <= 0.5 * self.depth
            or self.shank + self.relief + 1 >= self.flats / 2
            or not 3 <= self.nut / self.pitch <= 8
            or self.projection < self.pitch
            or self.projection + self.nut + self.pitch > self.thread_end
            or self.thread_end + self.pitch > self.length
        ):
            raise ValueError("incompatible thread dimensions")

    @property
    def thread_end(self):
        return self.pitch * self.turns

    @property
    def major(self):
        # Leave a distinct shoulder under the plain shank.
        return self.shank - 0.05

    def radius(self, phase):
        """Ideal trapezoidal radial wave: two flats and two linear flanks."""
        return self.major - self.depth * min(
            1, max(0, 4 * abs(math.remainder(phase, 1)) - 0.5)
        )

    def pose(self, travel):
        if not 0 <= number(travel) <= self.projection + self.nut + self.pitch:
            raise ValueError("outside insertion stroke")
        return {"dz_mm": -travel, "angle_deg": -360 * self.hand * travel / self.pitch}

    def controls(self):
        # The nut is pulled by half a pitch, or turned the wrong way over
        # a quarter pitch. Both offsets put a crest opposite a bore root.
        return {
            "straight": {"dz_mm": -self.pitch / 2, "angle_deg": 0},
            "reverse": {"dz_mm": -self.pitch / 4, "angle_deg": 90 * self.hand},
        }

    def profile_error(self):
        """Uniform radial error for the specific tensor Hermite construction."""
        # Cubic Hermite remainder <= max |f''''| / 384 on [0,1].
        # Azimuth and axial rotation each span <= 1/16 revolution. Bound
        # the two real coordinates separately and combine the errors for
        # the complex product of profile and axial rotation.
        h = math.tau / 16
        r = self.major + self.relief
        rot = math.sqrt(2) * h**4 / 384
        profile = math.sqrt(2) * (r * h**4 + self.depth * h**3) / 384
        delta = profile * (1 + rot) + r * rot + 1e-7
        # A Cartesian error can also change the comparison azimuth. The
        # radial slope is bounded on both flanks, including across the seam.
        angle = math.asin(delta / (self.major - self.depth))
        return delta + 4 * self.depth * (angle / math.tau + 1e-7 / self.pitch)

    def clearance(self, *, radial_error=0, lead_error=0):
        """A conservative Euclidean bound for correctly phased coaxial motion.

        radial_error applies to each member. lead_error bounds the total
        relative phase mismatch along the entire motion, expressed in mm.
        """
        if number(radial_error) < 0 or number(lead_error) < 0:
            raise ValueError("negative tolerance")
        error = self.profile_error() + radial_error
        radial = self.relief - 2 * error - 4 * self.depth * lead_error / self.pitch
        if radial <= 0:
            raise ValueError("thread clearance not established")
        # For a short segment starting on the nut, radius stays above half
        # the minor radius. Bound the gradient of r - R(theta/2pi - hand*z/p).
        floor = (self.major - self.depth) / 2
        slope = math.hypot(
            1, 4 * self.depth / self.pitch, 4 * self.depth / (math.tau * floor)
        )
        shoulder = self.thread_end - self.projection - self.nut
        return {
            "radial_lower_mm": radial,
            "distance_lower_mm": min(radial / slope, floor, shoulder),
            "profile_error_mm": self.profile_error(),
            "shoulder_gap_mm": shoulder,
            "engaged_turns": self.nut / self.pitch,
            "radial_interlock_mm": self.depth - self.relief - 2 * error,
        }


def _worker(folder, module, request, filename):
    subprocess.run(
        kernel(folder, module, attachment.encode(request).decode()),
        env=ENV,
        timeout=75,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    result = loads(critic._artifact(folder, filename))
    if result["request_id"] != key(request):
        raise ValueError("unbound thread measurements")
    return result


def validate(pair, parts, scans):
    if set(scans) != {*MEMBERS, *POSES, "controls"} or set(parts) != set(MEMBERS):
        raise ValueError("incomplete thread evidence")
    corner = pair.flats / math.sqrt(3)
    for kind in MEMBERS:
        facts = parts[kind]["facts"]
        nut = kind == "nut"
        a, b = (
            (pair.projection, pair.projection + pair.nut)
            if nut
            else (0, pair.length + pair.head)
        )
        bounds = [-corner, -pair.flats / 2, a, corner, pair.flats / 2, b]
        if (
            facts["solids"] != 1
            or facts["shells"] != 1
            or facts["edge_incidence_errors"]
            or facts["loose_entities"]
            or facts["boundary_euler"] != (0 if nut else 2)
            or not facts["volume_mm3"] > 0
            or not math.dist(facts["bounds"], bounds) < 1e-5
        ):
            raise ValueError("invalid thread member")
    leads = []
    samples = 0
    for name in (*MEMBERS, *POSES):
        expected = {name} if name in MEMBERS else set(MEMBERS)
        if set(scans[name]) != expected:
            raise ValueError("wrong thread pair")
        for kind, rows in scans[name].items():
            spans = (
                math.ceil(pair.nut / pair.pitch * 16)
                if kind == "nut"
                else math.ceil(pair.thread_end / pair.pitch * 16)
            )
            if [r["quarter"] for r in rows] != [0, 1, 2, 3]:
                raise ValueError("missing thread quarter")
            for row in rows:
                if (
                    not abs(row["signed_lead_mm"] - pair.hand * pair.pitch) < 1e-6
                    or row["spans"] != spans
                    or row["samples"] != 13 * (3 * spans + 1)
                    or not 0 <= row["max_error_mm"] < 1e-7 / 36
                ):
                    raise ValueError("inconsistent screw surface")
                leads.append(row["signed_lead_mm"])
                samples += row["samples"]
    validate_controls(pair, scans["controls"])
    return {
        "signed_lead_range_mm": [min(leads), max(leads)],
        "surface_samples": samples,
    }


def validate_controls(pair, controls):
    if set(controls) != set(pair.controls()):
        raise ValueError("missing interference controls")
    for name, pose in pair.controls().items():
        row = controls[name]
        if row["inside"] != [1, 1] or pose != row["pose"]:
            raise ValueError("unconfirmed interference")
        x, y, z = row["point_mm"]
        q = complex(x, y) * complex(
            math.cos(math.radians(pose["angle_deg"])),
            -math.sin(math.radians(pose["angle_deg"])),
        )
        if (
            not math.dist([q.real, q.imag, z - pose["dz_mm"]], row["nut_local_mm"])
            < 1e-7
        ):
            raise ValueError("inconsistent interference witness")
        for kind, (x, y, z) in zip(
            MEMBERS, [row["point_mm"], row["nut_local_mm"]], strict=True
        ):
            radius = pair.radius(
                math.atan2(y, x) / math.tau - pair.hand * z / pair.pitch
            )
            if kind == "bolt":
                inside = (
                    0 < z < pair.thread_end
                    and math.hypot(x, y) < radius - pair.profile_error()
                )
            else:
                inside = (
                    pair.projection < z < pair.projection + pair.nut
                    and radius + pair.relief + pair.profile_error()
                    < math.hypot(x, y)
                    < pair.flats / 2
                )
            if not inside:
                raise ValueError("witness outside thread")


def run(folder, pair, *, replay=False):
    if replay:
        recipes.private(folder)
    elif folder.exists() or folder.is_symlink():
        raise ValueError("use a new thread directory")
    request = {"dimensions": asdict(pair)}
    with TemporaryDirectory(dir=folder.parent) as tmp:
        work = Path(tmp)
        built = _worker(work, "cad.thread_worker", request, "result.json")
        parts = built["members"]
        assemblies = built["assemblies"]
        if set(assemblies) != set(POSES):
            raise ValueError("incomplete assembly exports")
        poses = {}
        for name, distance in zip(
            POSES,
            [
                0,
                pair.projection + pair.pitch / 4,
                pair.projection + pair.nut + pair.pitch,
            ],
            strict=True,
        ):
            poses[name] = pair.pose(distance)
            if (
                assemblies[name]["pose"] != poses[name]
                or assemblies[name]["travel_mm"] != distance
            ):
                raise ValueError("changed pose")
        hashes = {}
        for name in (*MEMBERS, *POSES):
            digest = attachment.digest(
                critic._artifact(work, name + ".step", 16 * 1024**2)
            )
            if digest != (parts if name in MEMBERS else assemblies)[name]["sha256"]:
                raise ValueError("changed thread export")
            hashes[name] = digest
        scanned = _worker(
            work,
            "cad.thread_scan_worker",
            {**request, "poses": poses, "hashes": hashes},
            "scan.json",
        )
        measurements = validate(pair, parts, scanned["scans"])
        report = {
            "schema": "data-gen/thread-pair/1",
            **request,
            "geometry_id": key(built),
            "scan_id": key(scanned),
            "exports": hashes,
            "nominal": pair.clearance(),
            "measurements": measurements,
            "manufacturing_qualified": False,
        }
        (work / "pair.json").write_bytes(attachment.encode(report))
        if replay:
            for path in work.iterdir():
                if path.read_bytes() != critic._artifact(
                    folder, path.name, 16 * 1024**2
                ):
                    raise ValueError("changed thread evidence")
        else:
            work.rename(folder)
    return {
        "pair_id": key(report),
        "replayed": replay,
        **measurements,
        **report["nominal"],
    }
