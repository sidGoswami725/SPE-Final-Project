import sys

import ipl_core


def test_python_baseline():
    assert sys.version_info >= (3, 12)


def test_package_imports_with_version():
    assert isinstance(ipl_core.__version__, str) and ipl_core.__version__
