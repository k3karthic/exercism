from pathlib import Path

from test_util import load_module


def test_load_module_registers_module_before_execution(tmp_path: Path) -> None:
    module_name = "loaded_test_module"
    module_path = tmp_path / "module.py"
    module_path.write_text(
        "import sys\n"
        "registered_during_execution = sys.modules[__name__].__dict__ is globals()\n"
    )

    module = load_module(module_name, module_path)

    assert module.registered_during_execution