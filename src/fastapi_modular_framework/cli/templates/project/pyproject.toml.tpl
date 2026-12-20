[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "{{ slug }}"
version = "0.1.0"
description = "{{ title }}"
requires-python = ">=3.12"
dependencies = [
    "{{ framework_requirement }}",
]

# Application code: the {{ package }} package and config/. Deploy with `pip install -r requirements.txt`.
[tool.setuptools.packages.find]
include = ["{{ package }}*", "config*"]

# Read by the framework CLI (`make:*`, `health`): the application package of this project.
[tool.fastapi-modular]
package = "{{ package }}"
{{ migrations_table }}