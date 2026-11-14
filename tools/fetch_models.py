"""Download the vendor SPICE models used by the simulations.

The TI models are "all rights reserved", so they are not committed. This
script fetches them from ti.com, checks each archive against a pinned
SHA-256, extracts the one file I use and applies the documented patches.

    python tools/fetch_models.py          # into sim/models/vendor/
"""

from __future__ import annotations

import hashlib
import re
import io
import sys
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

VENDOR_DIR = Path(__file__).resolve().parents[1] / "sim" / "models" / "vendor"
USER_AGENT = "Mozilla/5.0 (model fetch script)"
TIMEOUT_S = 60


@dataclass(frozen=True)
class Patch:
    """Replace one exact line of a model, with the reason written down."""

    old: str
    new: str
    reason: str


@dataclass(frozen=True)
class VendorModel:
    part: str
    url: str
    sha256: str
    member: str  # path of the model file inside the zip
    dest: str  # file name written in VENDOR_DIR
    patches: tuple[Patch, ...] = field(default_factory=tuple)
    # PSpice accepts ".param NAME VALUE" and tab/space-indented lines;
    # ngspice needs "NAME=VALUE" and then reports every parameter as
    # undefined. When True, whitespace is normalised and "=" inserted.
    pspice_params: bool = False


def _pspice_params_to_ngspice(text: str) -> str:
    # PSpice also allows trailing ";" comments, which would stop the
    # ".param NAME VALUE" rewrite below from matching the line.
    lines = [re.sub(r"[ \t]+", " ", line.split(";")[0]).strip() for line in text.split("\n")]
    text = "\n".join(lines)
    return re.sub(r"(?im)^(\.param) (\w+) ([^=\s]+)$", r"\1 \2=\3", text)


MODELS = (
    VendorModel(
        part="INA190A2",
        url="https://www.ti.com/lit/zip/SBOMB94",
        sha256="e926550a1b49a4e85bb6a6d3d963ead70003b009047375cf1d92b65c2235555b",
        member="ina190a2.lib",
        dest="ina190a2.lib",
        patches=(
            Patch(
                old="ECOMP OUT_CNTRL MID VALUE = {0.5*(SGN(V(N2,NR)) - ABS(SGN(V(N2,NR))) + 2)}",
                new="ECOMP OUT_CNTRL MID VALUE = {1}",
                reason=(
                    "The supply/enable supervisor (SGN steps feeding an N=0.001 diode) "
                    "stalls ngspice at t=6.8 us during power-up and gives a second, wrong "
                    "DC solution (output near 0 V at 10 uA). My circuit ties ENABLE to VS "
                    "and stays inside the supply range, so the block is forced to 'enabled'. "
                    "Gain, bandwidth, noise, offset and CMRR blocks are untouched."
                ),
            ),
        ),
    ),
    VendorModel(
        part="OPAx388",
        url="https://www.ti.com/lit/zip/SBOMAB3",
        sha256="14de8e547579764770304c6f973b9a698f84d723d042962ff4522e5290e2d116",
        member="OPAx388.LIB",
        dest="opax388.lib",
    ),
    VendorModel(
        part="INA333",
        # TINA version: the PSpice one (SBOM382) converges to a wrong
        # operating point in ngspice (23 mV instead of 600 mV at 10 uA).
        url="https://www.ti.com/lit/zip/SBOM310",
        sha256="376ac72b8df2414109c071d9482e85afa6c1f4b46cc46f1f15af1f1b27adaa2b",
        member="INA333.LIB",
        dest="ina333.lib",
    ),
    VendorModel(
        part="CSD13306W",
        # 12 V N-MOSFET, 8.8 mOhm typ at VGS = 4.5 V, VGS max +/-10 V:
        # the shunt bypass switch (S1..S3).
        url="https://www.ti.com/lit/zip/SLPM150",
        sha256="deb06d5529356033ea8a936c9f369a19b45a2040a8280787aeb24401f6e2266c",
        member="CSD13306W.LIB",
        dest="csd13306w.lib",
        pspice_params=True,
    ),
    VendorModel(
        part="CSD17483F4",
        # Small N-MOSFET (FemtoFET) for the threshold current sinks (J7).
        url="https://www.ti.com/lit/zip/SLPM078",
        sha256="8f90ddca6853f8e1c380c55ae4c3150a940fee226a360daac70853f9886739cc",
        member="CSD17483F4.lib",
        dest="csd17483f4.lib",
        pspice_params=True,
    ),
    VendorModel(
        part="TLV3501",
        # 4.5 ns comparator, input range beyond V+: watches each shunt (J3).
        url="https://www.ti.com/lit/zip/SBOMBU5",
        sha256="3f61b6eae05a5a734ee195160bfcc637fdd75a06c898f8fad15ca26a9b5d8e1e",
        member="tlv3501.lib",
        dest="tlv3501.lib",
    ),
    VendorModel(
        part="UCC27511",
        # Gate driver, 4.5-18 V, 13 ns. SLUM488 is the unencrypted model;
        # the larger SLUM283 package is marked $ENCRYPTED_LIB.
        url="https://www.ti.com/lit/zip/SLUM488",
        sha256="c8d98ceb27b482e9c280a1e48d521521e8804f01220f4ebc1e8cefe65b129c30",
        member="UCC27511_TRANS.LIB",
        dest="ucc27511.lib",
    ),
)


def _download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
        return response.read()


def _apply_patches(text: str, model: VendorModel) -> str:
    lines = text.splitlines()
    for patch in model.patches:
        hits = [i for i, line in enumerate(lines) if line.strip() == patch.old]
        if len(hits) != 1:
            raise RuntimeError(
                f"{model.part}: expected the patched line exactly once, found {len(hits)}"
            )
        lines[hits[0]] = f"* PATCHED: {patch.reason}\n{patch.new}"
    return "\n".join(lines) + "\n"


def fetch(model: VendorModel, dest_dir: Path = VENDOR_DIR) -> Path:
    """Download, verify, extract and patch one model. Returns its path."""
    archive = _download(model.url)
    digest = hashlib.sha256(archive).hexdigest()
    if digest != model.sha256:
        raise RuntimeError(
            f"{model.part}: SHA-256 mismatch for {model.url}\n"
            f"  obtenu  {digest}\n  attendu {model.sha256}\n"
            "TI may have published a new revision: check it before updating the hash."
        )

    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        raw = zf.read(model.member)
    # Latin-1 never fails on the odd byte in vendor comments.
    text = raw.decode("latin-1").replace("\r\n", "\n")
    if model.pspice_params:
        text = _pspice_params_to_ngspice(text)

    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / model.dest
    # Same bytes on Windows and Linux: write_text would emit CRLF on Windows.
    out.write_text(_apply_patches(text, model), encoding="latin-1", newline="\n")
    return out


def model_path(dest: str) -> Path:
    """Path of a fetched model, with a clear error if it is missing."""
    path = VENDOR_DIR / dest
    if not path.is_file():
        raise FileNotFoundError(f"{path} is missing: run python tools/fetch_models.py")
    return path


def main() -> int:
    for model in MODELS:
        path = fetch(model)
        note = f" ({len(model.patches)} patch)" if model.patches else ""
        print(f"{model.part:9s} -> {path.relative_to(VENDOR_DIR.parents[2])}{note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
