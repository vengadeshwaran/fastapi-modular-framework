"""Tests for CLI naming, templates and file generation (temp dirs only)."""

import ast
import os
from pathlib import Path

import pytest

from fastapi_modular_framework.cli.generators import (
    ControllerGenerator,
    FileGenerator,
    ModelGenerator,
    RepositoryGenerator,
    ServiceGenerator,
    TemplateEngine,
)
from fastapi_modular_framework.cli.utils.errors import (
    FileExistsCLIError,
    InvalidNameError,
    ProjectRootError,
    TemplateError,
    UnsafePathError,
)
from fastapi_modular_framework.cli.utils.naming import (
    parse_component_name,
    pluralize,
    to_pascal_case,
    to_snake_case,
)
from fastapi_modular_framework.cli.utils.paths import find_project_root

REAL_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A minimal fake project root (marker files only)."""
    (tmp_path / "manage.py").write_text("")
    (tmp_path / "app").mkdir()
    return tmp_path


def _compiles(path: Path) -> ast.Module:
    source = path.read_text()
    compile(source, str(path), "exec")
    return ast.parse(source)


# ---- naming --------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "suffix", "pascal", "snake"),
    [
        ("ProductController", "Controller", "Product", "product"),
        ("ProductService", "Service", "Product", "product"),
        ("ProductRepository", "Repository", "Product", "product"),
        ("Product", "", "Product", "product"),
        ("product", "", "Product", "product"),
        ("product_controller", "Controller", "Product", "product"),
        ("product-category", "", "ProductCategory", "product_category"),
        ("productCategoryService", "Service", "ProductCategory", "product_category"),
        ("URLShortener", "", "URLShortener", "url_shortener"),
        ("  Product  ", "", "Product", "product"),
        ("Order2Item", "", "Order2Item", "order2_item"),
    ],
)
def test_name_conversion(raw: str, suffix: str, pascal: str, snake: str) -> None:
    names = parse_component_name(raw, suffix)
    assert (names.pascal, names.snake) == (pascal, snake)


def test_case_helpers_and_pluralization() -> None:
    assert to_pascal_case("product_category") == "ProductCategory"
    assert to_snake_case("ProductCategory") == "product_category"
    assert [pluralize(w) for w in ("product", "category", "bus", "box", "match", "day")] == [
        "products",
        "categories",
        "buses",
        "boxes",
        "matches",
        "days",
    ]
    assert parse_component_name("ProductCategory").plural == "product_categories"


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "   ",
        "../evil",
        "..\\evil",
        "a/b",
        "a.b",
        "/etc/passwd",
        "..",
        "1Product",
        "_Product",
        "Prod uct!",
        "Prod$uct",
        "class",
        "None",
        "a" * 80,
        "Product\x00",
        "Controller",
    ],
)
def test_invalid_names_rejected(bad: str) -> None:
    with pytest.raises(InvalidNameError):
        parse_component_name(bad, "Controller" if bad == "Controller" else "")


# ---- template engine -------------------------------------------------------


def test_template_rendering_substitutes_variables() -> None:
    assert TemplateEngine.render_string("a {{ x }} b {{y}}", {"x": "1", "y": "2"}) == "a 1 b 2"


def test_template_missing_variable_raises() -> None:
    with pytest.raises(TemplateError, match="'z'"):
        TemplateEngine.render_string("{{ z }}", {})


def test_template_loading_rejects_unknown_and_traversing_names(tmp_path: Path) -> None:
    engine = TemplateEngine()
    with pytest.raises(TemplateError, match="not found"):
        engine.load("nope.tpl")
    with pytest.raises(TemplateError, match="Invalid template name"):
        engine.load("../templates/model.py.tpl")
    custom = TemplateEngine(tmp_path)
    (tmp_path / "t.tpl").write_text("Hi {{ who }}")
    assert custom.render("t.tpl", {"who": "there"}) == "Hi there"


def test_every_shipped_template_renders_and_compiles() -> None:
    context = {
        "app_package": "app",
        "name": "Widget",
        "class_name": "WidgetThing",
        "snake": "widget",
        "plural": "widgets",
        "human": "widget",
        "table_name": "widgets",
    }
    engine = TemplateEngine()
    for template in sorted((REAL_ROOT / "src/fastapi_modular_framework/cli/templates").glob("*.tpl")):
        rendered = engine.render(template.name, context)
        compile(rendered, template.name, "exec")
        assert "{{" not in rendered and rendered.endswith("\n")


# ---- file generator --------------------------------------------------------


def test_file_generator_creates_missing_directories(project: Path) -> None:
    result = FileGenerator(project).write("app/new/deep", "x.py", "print(1)\n")
    assert result.path.read_text() == "print(1)\n"
    assert result.relative_path.as_posix() == "app/new/deep/x.py"
    assert not result.overwritten


def test_file_generator_never_overwrites_without_force(project: Path) -> None:
    writer = FileGenerator(project)
    writer.write("app", "x.py", "original\n")
    with pytest.raises(FileExistsCLIError, match="--force"):
        writer.write("app", "x.py", "new\n")
    assert (project / "app/x.py").read_text() == "original\n"


def test_file_generator_force_overwrites(project: Path) -> None:
    writer = FileGenerator(project)
    writer.write("app", "x.py", "original\n")
    result = writer.write("app", "x.py", "new\n", force=True)
    assert result.overwritten and (project / "app/x.py").read_text() == "new\n"


@pytest.mark.parametrize(
    ("directory", "filename"),
    [("app", "../../escape.py"), ("../outside", "x.py"), ("app", "/tmp/abs.py")],
)
def test_file_generator_blocks_path_traversal(project: Path, directory: str, filename: str) -> None:
    with pytest.raises(UnsafePathError):
        FileGenerator(project).write(directory, filename, "x")
    assert not (project.parent / "escape.py").exists()
    assert not (project.parent / "outside").exists()


def test_file_generator_blocks_symlinked_directory_escape(project: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    outside = tmp_path_factory.mktemp("outside")
    (project / "app/controllers").symlink_to(outside, target_is_directory=True)
    with pytest.raises(UnsafePathError):
        ControllerGenerator(project).generate("Product")
    assert list(outside.iterdir()) == []


def test_file_generator_force_does_not_follow_symlink_out_of_project(project: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    outside = tmp_path_factory.mktemp("outside") / "secret.py"
    outside.write_text("keep")
    (project / "app/services").mkdir()
    (project / "app/services/product_service.py").symlink_to(outside)
    with pytest.raises(UnsafePathError):
        ServiceGenerator(project).generate("Product", force=True)
    assert outside.read_text() == "keep"


# ---- generators ------------------------------------------------------------


def test_controller_generation_follows_project_conventions(project: Path) -> None:
    result = ControllerGenerator(project).generate("ProductController")
    assert result.write.relative_path.as_posix() == "app/controllers/product_controller.py"
    tree = _compiles(project / "app/controllers/product_controller.py")
    functions = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    assert functions == {
        "list_products_controller",
        "get_product_controller",
        "create_product_controller",
        "update_product_controller",
        "delete_product_controller",
    }


def test_model_generation_uses_existing_base(project: Path) -> None:
    result = ModelGenerator(project).generate("Product")
    assert result.write.relative_path.as_posix() == "app/models/product.py"
    source = (project / "app/models/product.py").read_text()
    _compiles(project / "app/models/product.py")
    assert "from fastapi_modular_framework.database.base import Base" in source
    assert "class Product(Base):" in source
    assert '__tablename__ = "products"' in source
    assert "DeclarativeBase" not in source and "create_engine" not in source
    assert any("app/models/__init__.py" in note for note in result.notes)


def test_service_without_repository_is_standalone(project: Path) -> None:
    ServiceGenerator(project).generate("ProductService")
    source = (project / "app/services/product_service.py").read_text()
    _compiles(project / "app/services/product_service.py")
    assert "class ProductService:" in source and "ProductRepository" not in source.split("TODO")[0]


def test_service_with_repository_is_wired_to_it(project: Path) -> None:
    RepositoryGenerator(project).generate("Product")
    ServiceGenerator(project).generate("Product")
    source = (project / "app/services/product_service.py").read_text()
    _compiles(project / "app/services/product_service.py")
    assert "from app.repositories.product_repository import ProductRepository" in source
    assert "def __init__(self, product_repository: ProductRepository)" in source


def test_repository_without_model_is_skeleton_with_note(project: Path) -> None:
    result = RepositoryGenerator(project).generate("ProductRepository")
    source = (project / "app/repositories/product_repository.py").read_text()
    _compiles(project / "app/repositories/product_repository.py")
    assert "fastapi_modular_framework.models" not in source and "def __init__(self, db: Session)" in source
    assert result.notes


def test_repository_with_model_has_crud_on_session(project: Path) -> None:
    ModelGenerator(project).generate("Product")
    result = RepositoryGenerator(project).generate("ProductRepository")
    source = (project / "app/repositories/product_repository.py").read_text()
    tree = _compiles(project / "app/repositories/product_repository.py")
    assert "from app.models.product import Product" in source
    assert "DatabaseOperationError" in source and not result.notes
    methods = {n.name for c in tree.body if isinstance(c, ast.ClassDef) for n in c.body if isinstance(n, ast.FunctionDef)}
    assert {"__init__", "create", "get_by_id", "get_all", "update", "delete"} <= methods


def test_duplicate_generation_protected_and_force_works(project: Path) -> None:
    generator = ServiceGenerator(project)
    generator.generate("Product")
    path = project / "app/services/product_service.py"
    path.write_text("# my edits\n")
    with pytest.raises(FileExistsCLIError):
        generator.generate("ProductService")
    assert path.read_text() == "# my edits\n"
    generator.generate("ProductService", force=True)
    assert "class ProductService" in path.read_text()


def test_name_variants_map_to_same_file(project: Path) -> None:
    ServiceGenerator(project).generate("product")
    with pytest.raises(FileExistsCLIError):
        ServiceGenerator(project).generate("product_service")


def test_invalid_name_writes_nothing(project: Path) -> None:
    with pytest.raises(InvalidNameError):
        ModelGenerator(project).generate("../evil")
    assert not (project / "app/models").exists()


def test_generators_do_not_touch_unrelated_files(project: Path) -> None:
    (project / "app/models").mkdir()
    init = project / "app/models/__init__.py"
    init.write_text("# untouched\n")
    ModelGenerator(project).generate("Product")
    assert init.read_text() == "# untouched\n"
    assert sorted(p.name for p in (project / "app/models").iterdir()) == ["__init__.py", "product.py"]


# ---- project root ----------------------------------------------------------


def test_find_project_root_from_nested_directory(project: Path) -> None:
    nested = project / "app" / "deep"
    nested.mkdir()
    assert find_project_root(nested) == project.resolve()


def test_find_project_root_errors_outside_a_project(tmp_path: Path) -> None:
    with pytest.raises(ProjectRootError, match="Project root not found"):
        find_project_root(tmp_path)


def test_real_project_was_not_modified_by_generator_tests() -> None:
    for rel in ("app/models/product.py", "app/services/product_service.py", "app/controllers/product_controller.py"):
        assert not (REAL_ROOT / rel).exists()
    assert os.path.exists(REAL_ROOT / "manage.py")


# ---- shared repository exception ------------------------------------------------


def test_shared_database_operation_error_is_the_same_class_everywhere() -> None:
    from fastapi_modular_framework.repositories import DatabaseOperationError as from_package
    from fastapi_modular_framework.repositories.exceptions import DatabaseOperationError as shared
    from fastapi_modular_framework.repositories.refresh_token_repository import DatabaseOperationError as from_tokens
    from fastapi_modular_framework.repositories.role_repository import DatabaseOperationError as from_roles
    from fastapi_modular_framework.repositories.user_repository import DatabaseOperationError as legacy

    assert shared is legacy is from_package is from_roles is from_tokens
    assert shared.__module__ == "fastapi_modular_framework.repositories.exceptions"
    assert issubclass(shared, Exception)


def test_existing_user_repository_imports_remain_compatible() -> None:
    from fastapi_modular_framework.repositories.user_repository import (
        DatabaseOperationError,
        DuplicateEmailError,
        UserRepository,
    )

    assert all([DatabaseOperationError, DuplicateEmailError, UserRepository])


def test_exceptions_module_has_no_imports_from_other_repositories() -> None:
    tree = ast.parse((REAL_ROOT / "src/fastapi_modular_framework/repositories/exceptions.py").read_text())
    assert not [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]


def test_importing_exceptions_first_does_not_cause_circular_import() -> None:
    import subprocess
    import sys

    for module in ("fastapi_modular_framework.repositories.exceptions", "fastapi_modular_framework.repositories.user_repository", "fastapi_modular_framework.repositories"):
        proc = subprocess.run(
            [sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(REAL_ROOT)!r}); import {module}"],
            cwd=REAL_ROOT,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stderr


def test_generated_repository_uses_shared_exception_without_user_repository(project: Path) -> None:
    ModelGenerator(project).generate("Product")
    RepositoryGenerator(project).generate("ProductRepository")
    path = project / "app/repositories/product_repository.py"
    source = path.read_text()
    _compiles(path)
    assert "from fastapi_modular_framework.repositories.exceptions import DatabaseOperationError" in source
    assert "user_repository" not in source
    assert "UserRepository" not in source
    imports = [
        n.module
        for n in ast.walk(ast.parse(source))
        if isinstance(n, ast.ImportFrom) and n.module
    ]
    assert not [m for m in imports if m.startswith("fastapi_modular_framework.repositories.") and m != "fastapi_modular_framework.repositories.exceptions"]


def test_repository_template_itself_has_no_user_coupling() -> None:
    for name in ("repository.py.tpl", "repository_basic.py.tpl"):
        text = (REAL_ROOT / "src/fastapi_modular_framework/cli/templates" / name).read_text()
        assert "user_repository" not in text and "UserRepository" not in text


def test_generated_repository_crud_works_against_sqlite(project: Path, tmp_path: Path) -> None:
    """Execute a generated repository + model in an isolated interpreter."""
    import subprocess
    import sys
    import textwrap

    ModelGenerator(project).generate("Widget")
    RepositoryGenerator(project).generate("WidgetRepository")
    # Reuse the real framework modules (Base, exceptions) from the project under test.
    script = textwrap.dedent(
        f"""
        import importlib.util, sys
        sys.path.insert(0, {str(REAL_ROOT)!r})
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from fastapi_modular_framework.database.base import Base

        def load(dotted, path):
            spec = importlib.util.spec_from_file_location(dotted, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[dotted] = module
            spec.loader.exec_module(module)
            return module

        model = load("app.models.widget", {str(project / "app/models/widget.py")!r})
        repo_module = load(
            "app.repositories.widget_repository",
            {str(project / "app/repositories/widget_repository.py")!r},
        )
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine, tables=[model.Widget.__table__])
        with sessionmaker(bind=engine)() as db:
            repo = repo_module.WidgetRepository(db)
            w = repo.create()
            assert repo.get_by_id(w.id).id == w.id
            assert len(repo.get_all()) == 1
            repo.delete(w)
            assert repo.get_by_id(w.id) is None
            print("OK")
        """
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-c", script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0 and "OK" in proc.stdout, proc.stderr


# ---- lightweight repositories package ----------------------------------------------

import subprocess  # noqa: E402
import sys  # noqa: E402
import textwrap  # noqa: E402

REPOSITORY_MODULES = (
    "fastapi_modular_framework.repositories.user_repository",
    "fastapi_modular_framework.repositories.role_repository",
    "fastapi_modular_framework.repositories.refresh_token_repository",
)


def _isolated(code: str, cwd: Path = REAL_ROOT) -> subprocess.CompletedProcess[str]:
    """Run ``code`` in a fresh interpreter with the real project importable."""
    script = f"import sys; sys.path.insert(0, {str(REAL_ROOT)!r})\n" + textwrap.dedent(code)
    return subprocess.run(
        [sys.executable, "-I", "-c", script], cwd=cwd, capture_output=True, text=True
    )


def _loaded(modules: tuple[str, ...] = REPOSITORY_MODULES) -> str:
    return f"print([m for m in {modules!r} if m in sys.modules])"


def test_importing_exceptions_does_not_load_other_repositories() -> None:
    proc = _isolated(
        "import fastapi_modular_framework.repositories.exceptions\n" + _loaded()
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "[]"


def test_importing_database_operation_error_loads_no_repository_modules() -> None:
    proc = _isolated(
        "from fastapi_modular_framework.repositories.exceptions import DatabaseOperationError\n"
        "import fastapi_modular_framework.repositories\n"
        + _loaded()
        + "\nprint(sorted(m for m in sys.modules if m.startswith('fastapi_modular_framework.repositories')))"
    )
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.strip().splitlines()
    assert lines[0] == "[]"
    assert lines[1] == "['fastapi_modular_framework.repositories', 'fastapi_modular_framework.repositories.exceptions']"


@pytest.mark.parametrize(
    ("module", "must_not_load"),
    [
        ("fastapi_modular_framework.repositories.role_repository", ("user_repository", "refresh_token_repository")),
        ("fastapi_modular_framework.repositories.refresh_token_repository", ("user_repository", "role_repository")),
    ],
)
def test_importing_one_repository_does_not_load_the_others(module: str, must_not_load: tuple[str, ...]) -> None:
    proc = _isolated(f"import {module}\n" + _loaded())
    assert proc.returncode == 0, proc.stderr
    for other in must_not_load:
        assert other not in proc.stdout


def test_package_level_exports_remain_compatible_and_lazy() -> None:
    proc = _isolated(
        """
        import fastapi_modular_framework.repositories as pkg
        assert "fastapi_modular_framework.repositories.user_repository" not in sys.modules
        from fastapi_modular_framework.repositories import (
            DatabaseOperationError, DuplicateEmailError,
            RefreshTokenRepository, RoleRepository, UserRepository,
        )
        from fastapi_modular_framework.repositories.user_repository import UserRepository as direct
        assert UserRepository is direct
        assert pkg.DatabaseOperationError is DatabaseOperationError
        assert set(pkg.__all__) <= set(dir(pkg))
        try:
            pkg.DoesNotExist
        except AttributeError as exc:
            print("OK", exc)
        """
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.startswith("OK")


def test_generated_repository_does_not_load_user_repository(project: Path) -> None:
    ModelGenerator(project).generate("Widget")
    RepositoryGenerator(project).generate("WidgetRepository")
    proc = _isolated(
        f"""
        import importlib.util
        def load(dotted, path):
            spec = importlib.util.spec_from_file_location(dotted, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[dotted] = module
            spec.loader.exec_module(module)
        load("app.models.widget", {str(project / "app/models/widget.py")!r})
        load("app.repositories.widget_repository", {str(project / "app/repositories/widget_repository.py")!r})
        """
        + _loaded(),
        cwd=project,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "[]"


def test_user_repository_functionality_unchanged_after_lazy_package() -> None:
    proc = _isolated(
        """
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from fastapi_modular_framework.database.base import Base
        from fastapi_modular_framework.repositories import DuplicateEmailError, UserRepository
        import fastapi_modular_framework.models
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        with sessionmaker(bind=engine)() as db:
            repo = UserRepository(db)
            user = repo.create(name="A", email="a@example.com", password_hash="h")
            assert repo.get_by_email("a@example.com").id == user.id
            assert repo.get_by_id(user.id).name == "A"
            assert len(repo.get_all()) == 1
            try:
                repo.create(name="B", email="a@example.com", password_hash="h")
            except DuplicateEmailError:
                print("OK")
        """
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "OK"
