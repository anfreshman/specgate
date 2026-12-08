"""SpecGate: Full-stack executable PRD IR, Z3 formal verifier, LLM compiler, and conformance engine."""

from specgate.browser_adapter import SpecMockServer, verify_frontend_with_playwright
from specgate.codegen import (
    GeneratedBundle,
    generate_fullstack_bundle,
    generate_sqlite_backend_code,
    generate_typescript_sdk,
)
from specgate.compiler import CompilationResult, OpenAICompatibleClient, compile_prd_file
from specgate.ir import ActionSpec, ApiBinding, ControlSpec, ErrorSpec, FieldSpec, SpecIR, ViewSpec
from specgate.pipeline import BuildCertificate, build_and_verify_spec, run_adversarial_backend_suite
from specgate.repair import RepairResult, repair_backend_code
from specgate.upgrade import DeltaSpec, UpgradeFinding, UpgradeReport, check_upgrade, merge_spec
from specgate.verifier import (
    DiffReport,
    RaceCondition,
    VerificationReport,
    detect_race_conditions,
    diff_specs,
    verify_spec,
)

__all__ = [
    "ActionSpec",
    "ApiBinding",
    "BuildCertificate",
    "CompilationResult",
    "ControlSpec",
    "DeltaSpec",
    "DiffReport",
    "ErrorSpec",
    "FieldSpec",
    "GeneratedBundle",
    "OpenAICompatibleClient",
    "RaceCondition",
    "RepairResult",
    "SpecIR",
    "SpecMockServer",
    "UpgradeFinding",
    "UpgradeReport",
    "VerificationReport",
    "ViewSpec",
    "build_and_verify_spec",
    "check_upgrade",
    "compile_prd_file",
    "detect_race_conditions",
    "diff_specs",
    "generate_fullstack_bundle",
    "generate_sqlite_backend_code",
    "generate_typescript_sdk",
    "merge_spec",
    "repair_backend_code",
    "run_adversarial_backend_suite",
    "verify_frontend_with_playwright",
    "verify_spec",
]
