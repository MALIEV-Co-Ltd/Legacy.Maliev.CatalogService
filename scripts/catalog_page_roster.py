"""Catalog #155. Enrol the ten native material page cases after the complete #140 roster."""
import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location("catalog_metrics_roster", Path(__file__).with_name("catalog_metrics_roster.py"))
metrics = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(metrics)

METRICS = metrics.METRICS
FULL_COUNT = metrics.FULL_COUNT + 10
APPLICATION = "Legacy.Maliev.CatalogService.Tests.Application.CatalogApplicationServiceTests"
APPLICATION_METHOD = "GetMaterialsAsync_DistantPage_PreservesFilteredTotalsWithoutRepeatingMaterials"
HTTP = "Legacy.Maliev.CatalogService.Tests.Integration.MaterialPageOffsetHttpTests"
HTTP_METHOD = "PastEndPage_LargeOffsetReturnsNotFoundWithoutRepeatingMaterials"
PAGE_CASES = (
    ("1ee4abec-9230-625d-b4cd-5d02166f17ce",
     "6830bac3ad8881e7e5fa290942b07f820bac11057124073821fee0e38ad6bb3a", APPLICATION, APPLICATION_METHOD),
    ("6c650c3e-fa1f-077e-00f0-95cdde1a96b2",
     "ad2543c5ea3ef2a240f0e6f3939c9011cc9e9b22a981c67a08b157b611b16ebe", APPLICATION, APPLICATION_METHOD),
    ("316039df-f724-7f5f-8711-61a6d8351bd6",
     "58b5a9f14bacc225f0b72322262e100228cc411ca1ef9199978669be75bbd0d0", APPLICATION, APPLICATION_METHOD),
    ("056fca55-fd84-5f53-fa36-1a2f4c8e8054",
     "87caaca2340bd7b09df49c81c10aa86895c8ca74bf433e91ebafd3fcf7c59ca8", APPLICATION, APPLICATION_METHOD),
    ("f58d48a7-440c-b528-5000-24bf4c17830a",
     "a5bfc1ac69c0f2defe070053d8676a51256bb1f8907b7857b3580748f0a39cab", APPLICATION, APPLICATION_METHOD),
    ("a978ac2a-4375-d604-e410-aa0cc5c6218a",
     "6f2e0269cd62aad9e23cc9b27456687ff52b0f4a82caab164f794f3ff6a8e412", APPLICATION, APPLICATION_METHOD),
    ("e47ab899-4cd3-762c-598a-636c0525ab7d",
     "a4b9d0126a14342a2f5e5239999417320e56742eec13822a133161b7977b0144", HTTP, HTTP_METHOD),
    ("6f11f561-d473-e8d4-aeb4-382c63520672",
     "1f39b8a52ac60b69a5cdfb8d94ebf119d4b7682243efb1c53198723075eadc83", HTTP, HTTP_METHOD),
    ("318fa461-bfca-82ab-e9cb-164d23259739",
     "9f01f5eadfbdf60689734a9ccda672203d422726c15ea6e418ff83c2d33935a4", HTTP, HTTP_METHOD),
    ("2d4cd2d1-ae07-17b1-e2a4-2ed973c807e3",
     "44c8a710566b17097d1a4c41c04a343fa003cb65189a1c0f5f2d2e0a9eb5e998", HTTP, HTTP_METHOD),
)
EXPECTED_DIGEST = "00cbbf2de54dbdf230996f09eba14e444024851d3ffea8b7921d0b0f0a3dd9c7"


def successor_digest(rows):
    """Compare identities only. A forecast cannot establish execution."""
    metrics.require(len(rows) == FULL_COUNT, "require original 4757 plus ten Catalog page cases")
    metrics.require(all(rows.count(case) == 1 for case in PAGE_CASES), "missing or duplicate exact Catalog page case")
    metrics.successor_digest(tuple(row for row in rows if row not in PAGE_CASES))
    metrics.require(metrics.digest(rows) == EXPECTED_DIGEST, "full Catalog page roster mismatch")
    return EXPECTED_DIGEST


def verify_successor(data):
    """Accept exactly one passing native TRX, including every original identity."""
    return successor_digest(metrics.identities(data))
