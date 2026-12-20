"""Tests for STEP 6 Phase 3: scaffolding generators, interactive menu, health check."""

import ast
from collections.abc import Callable, Generator
import importlib.util
import logging
from pathlib import Path
import py_compile
import re
import shutil
import sqlite3
import subprocess
import sys
import textwrap
from types import ModuleType

import pytest
from typer.testing import CliRunner

from fastapi_modular_framework.cli.commands import make_menu
from fastapi_modular_framework.cli.commands.make_targets import MAKE_TARGETS, find_target
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.generators import (
    CommandGenerator,
    CrudGenerator,
    MiddlewareGenerator,
    ProviderGenerator,
    ResourceGenerator,
    TemplateEngine,
)
from fastapi_modular_framework.cli.main import create_cli
from tests.helpers import make_app_project
from fastapi_modular_framework.cli.registry import get_command_specs, register_commands
from fastapi_modular_framework.cli.services import health as health_service
from fastapi_modular_framework.cli.services.health import REQUIRED_DIRECTORIES, HealthChecker, Status
from fastapi_modular_framework.cli.utils.errors import FileExistsCLIError, InvalidNameError, UnsafePathError, TemplateError
from fastapi_modular_framework.core import config as app_config

REAL_ROOT = Path(__file__).resolve().parents[1]
SCAFFOLD = REAL_ROOT / "src/fastapi_modular_framework/cli/templates/scaffold"
runner = CliRunner()


def invoke(*args: str, input: str | None = None):  # type: ignore[no-untyped-def]
    return runner.invoke(create_cli(), list(args), input=input)


@pytest.fixture(autouse=True)
def restore_logging_state() -> Generator[None, None, None]:
    """alembic/env.py reconfigures logging; restore it after each test."""
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    disabled = {n: lg.disabled for n, lg in logging.root.manager.loggerDict.items() if isinstance(lg, logging.Logger)}
    yield
    root.handlers[:] = handlers
    root.setLevel(level)
    for name, lg in logging.root.manager.loggerDict.items():
        if isinstance(lg, logging.Logger):
            lg.disabled = disabled.get(name, False)


def copy_project(destination: Path, *, with_alembic: bool = True) -> Path:
    """A throw-away copy of the real project (code only, no caches)."""
    make_app_project(destination, alembic=with_alembic)
    (destination / "tests").mkdir()
    return destination


def skeleton(root: Path) -> Path:
    """Minimal fake project (markers only) for generator tests."""
    (root / "manage.py").write_text("")
    (root / "app").mkdir()
    return root


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = skeleton(tmp_path / "proj") if (tmp_path / "proj").mkdir() is None else tmp_path / "proj"
    monkeypatch.chdir(root)
    return root


def load_module(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def compiles(path: Path) -> ast.Module:
    py_compile.compile(str(path), doraise=True, cfile=str(path) + "c")
    Path(str(path) + "c").unlink()
    return ast.parse(path.read_text())


CRUD_FILES = (
    "app/models/product.py",
    "app/schemas/product.py",
    "app/repositories/product_repository.py",
    "app/services/product_service.py",
    "app/controllers/product_controller.py",
    "app/api/routes/products.py",
)


# ---- template engine ------------------------------------------------------------------


def test_scaffold_templates_render_with_full_context_and_compile() -> None:
    context = {
        "app_package": "app",
        "name": "Widget", "class_name": "WidgetThing", "snake": "widget", "plural": "widgets",
        "human": "widget", "table_name": "widgets", "title": "Widget", "plural_title": "Widgets",
        "route_prefix": "widgets", "command_name": "make:widget",
    }
    engine = TemplateEngine()
    templates = sorted(SCAFFOLD.glob("*.tpl"))
    assert len(templates) == 8
    for template in templates:
        rendered = engine.render(f"scaffold/{template.name}", context)
        compile(rendered, template.name, "exec")
        assert "{{" not in rendered and rendered.endswith("\n")


@pytest.mark.parametrize("bad", ["../templates/model.py.tpl", "/etc/passwd", "scaffold/../../x.tpl", "a\\b.tpl", ""])
def test_template_loader_still_rejects_traversal(bad: str) -> None:
    with pytest.raises(TemplateError):
        TemplateEngine().load(bad)


# ---- make:crud --------------------------------------------------------------------------


def test_crud_generates_all_files_that_compile(project: Path) -> None:
    result = invoke("make:crud", "Product")
    assert result.exit_code == 0, result.output
    assert "Creating CRUD module: Product" in result.output
    for label in ("Model", "Schema", "Repository", "Service", "Controller", "API route"):
        assert f"[OK] {label} created" in result.output
    assert "CRUD module generated successfully." in result.output
    for rel in CRUD_FILES:
        assert rel in result.output  # every path is displayed
        compiles(project / rel)


def test_crud_follows_project_architecture(project: Path) -> None:
    invoke("make:crud", "ProductCategory")
    route = (project / "app/api/routes/product_categories.py").read_text()
    controller = (project / "app/controllers/product_category_controller.py").read_text()
    service = (project / "app/services/product_category_service.py").read_text()
    repo = (project / "app/repositories/product_category_repository.py").read_text()
    model = (project / "app/models/product_category.py").read_text()
    assert 'prefix="/product-categories"' in route and 'tags=["Product Categories"]' in route
    assert "get_db" in route and "require_roles" in route and "get_current_user" in route
    assert "ProductCategoryService(ProductCategoryRepository(db))" in controller
    assert "def __init__(self, product_category_repository: ProductCategoryRepository)" in service
    assert "from fastapi_modular_framework.repositories.exceptions import DatabaseOperationError" in repo
    assert "UserRepository" not in repo + service + controller
    assert "from fastapi_modular_framework.database.base import Base" in model and '__tablename__ = "product_categories"' in model


def test_crud_route_every_endpoint_requires_authentication(project: Path) -> None:
    invoke("make:crud", "Product")
    tree = compiles(project / "app/api/routes/products.py")
    handlers = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.decorator_list]
    assert len(handlers) == 5
    for handler in handlers:
        source = ast.unparse(handler.args)
        assert "get_current_user" in source or "require_roles" in source, handler.name


def test_crud_does_not_register_routes_or_touch_other_files(project: Path) -> None:
    (project / "app/api").mkdir(parents=True)
    router = project / "app/api/router.py"
    router.write_text("# untouched\n")
    models_init = project / "app/models" / "__init__.py"
    models_init.parent.mkdir()
    models_init.write_text("# untouched\n")
    invoke("make:crud", "Product")
    assert router.read_text() == "# untouched\n" and models_init.read_text() == "# untouched\n"
    created = {p.relative_to(project).as_posix() for p in project.rglob("*.py")} - {"app/api/router.py", "app/models/__init__.py", "manage.py"}
    assert created == set(CRUD_FILES)
    assert "Register the route in app/api/router.py" in invoke("make:crud", "Other").output


def test_crud_duplicate_blocked_and_nothing_written(project: Path) -> None:
    (project / "app/services").mkdir(parents=True)
    existing = project / "app/services/product_service.py"
    existing.write_text("# mine\n")
    result = invoke("make:crud", "Product")
    assert result.exit_code == 1
    assert "app/services/product_service.py" in result.output and "--force" in result.output
    assert existing.read_text() == "# mine\n"
    assert not (project / "app/models").exists()  # all-or-nothing
    assert not (project / "app/api").exists()


def test_crud_second_run_changes_nothing_without_force(project: Path) -> None:
    invoke("make:crud", "Product")
    before = {rel: (project / rel).read_text() for rel in CRUD_FILES}
    (project / CRUD_FILES[0]).write_text("# edited\n")
    before[CRUD_FILES[0]] = "# edited\n"
    assert invoke("make:crud", "Product").exit_code == 1
    assert {rel: (project / rel).read_text() for rel in CRUD_FILES} == before


def test_crud_force_overwrites_all_files(project: Path) -> None:
    invoke("make:crud", "Product")
    for rel in CRUD_FILES:
        (project / rel).write_text("# edited\n")
    result = invoke("make:crud", "Product", "--force")
    assert result.exit_code == 0 and "overwritten" in result.output
    for rel in CRUD_FILES:
        assert "edited" not in (project / rel).read_text()
        compiles(project / rel)


@pytest.mark.parametrize("bad", ["../evil", "a/b", "1abc", "class", "", "Prod uct!", "a.b"])
def test_crud_invalid_names_rejected(project: Path, bad: str) -> None:
    result = invoke("make:crud", bad)
    assert result.exit_code == 2
    assert not (project / "app/models").exists() and not (project / "app/schemas").exists()


def test_crud_blocks_symlink_escape(tmp_path: Path, project: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (project / "app/models").symlink_to(outside, target_is_directory=True)
    result = invoke("make:crud", "Product")
    assert result.exit_code == 2
    assert list(outside.iterdir()) == []
    assert not (project / "app/schemas").exists()


def test_crud_generator_class_validates_before_writing(project: Path) -> None:
    with pytest.raises(InvalidNameError):
        CrudGenerator(project).generate("../x")
    with pytest.raises(UnsafePathError):
        CrudGenerator(project).parts[0][1].writer.resolve("../outside", "x.py")
    CrudGenerator(project).generate("Product")
    with pytest.raises(FileExistsCLIError):
        CrudGenerator(project).generate("Product")


def run_isolated(code: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    script = f"import sys; sys.path.insert(0, {str(cwd)!r})\n" + textwrap.dedent(code)
    return subprocess.run([sys.executable, "-I", "-c", script], cwd=cwd, capture_output=True, text=True)


def test_generated_crud_module_works_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = copy_project(tmp_path / "proj", with_alembic=False)
    monkeypatch.chdir(root)
    assert invoke("make:crud", "Product").exit_code == 0
    proc = run_isolated(
        """
        from types import SimpleNamespace
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from sqlalchemy.pool import StaticPool
        from fastapi_modular_framework.database.base import Base
        from fastapi_modular_framework.database.session import get_db
        from fastapi_modular_framework.dependencies.auth import get_current_user
        from fastapi_modular_framework.framework.exception_handlers import register_exception_handlers
        import app.models.product
        from app.api.routes.products import router

        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine, expire_on_commit=False)

        def db():
            s = Session()
            try:
                yield s
            finally:
                s.close()

        def build(role):
            app = FastAPI(); register_exception_handlers(app); app.include_router(router)
            app.dependency_overrides[get_db] = db
            if role:
                user = SimpleNamespace(id=1, is_active=True, roles=[SimpleNamespace(name=role)])
                app.dependency_overrides[get_current_user] = lambda: user
            return TestClient(app)

        anon, admin, member = build(None), build("super_admin"), build("user")
        assert anon.get("/products").status_code == 401
        assert anon.post("/products", json={"name": "x"}).status_code == 401
        created = admin.post("/products", json={"name": " Widget ", "description": "d"})
        assert created.status_code == 201 and created.json()["name"] == "Widget"
        pid = created.json()["id"]
        assert set(created.json()) == {"id", "name", "description", "created_at", "updated_at"}
        assert member.get("/products").status_code == 200
        assert member.get(f"/products/{pid}").status_code == 200
        assert member.post("/products", json={"name": "y"}).status_code == 403
        assert member.delete(f"/products/{pid}").status_code == 403
        assert admin.put(f"/products/{pid}", json={"description": None}).json()["description"] is None
        assert admin.put(f"/products/{pid}", json={}).status_code == 422
        assert admin.put(f"/products/{pid}", json={"name": None}).status_code == 422
        assert admin.post("/products", json={"name": "   "}).status_code == 422
        assert admin.delete(f"/products/{pid}").json()["success"] is True
        missing = admin.get(f"/products/{pid}")
        assert missing.status_code == 404 and missing.json()["error_code"] == "RESOURCE_NOT_FOUND"
        print("E2E-OK")
        """,
        root,
    )
    assert proc.returncode == 0 and "E2E-OK" in proc.stdout, proc.stderr[-2000:]


# ---- make:resource ----------------------------------------------------------------------


def test_resource_generates_four_schemas(project: Path) -> None:
    result = invoke("make:resource", "Product")
    assert result.exit_code == 0 and "app/schemas/product.py" in result.output
    tree = compiles(project / "app/schemas/product.py")
    classes = {n.name for n in tree.body if isinstance(n, ast.ClassDef)}
    assert classes == {"ProductCreate", "ProductUpdate", "ProductResponse", "ProductListResponse"}


def test_resource_schemas_are_pydantic_v2_and_validate(project: Path) -> None:
    invoke("make:resource", "Product")
    source = (project / "app/schemas/product.py").read_text()
    assert "ConfigDict(from_attributes=True)" in source and "field_validator" in source
    assert "class Config" not in source and "@validator" not in source and "orm_mode" not in source

    schemas = load_module(project / "app/schemas/product.py", "generated_product_schemas")
    from pydantic import ValidationError

    assert schemas.ProductCreate(name="  A  ").name == "A"
    for bad in ({"name": ""}, {"name": "   "}, {"name": "x" * 101}, {}):
        with pytest.raises(ValidationError):
            schemas.ProductCreate(**bad)
    for bad in ({}, {"name": None}, {"name": " "}):
        with pytest.raises(ValidationError):
            schemas.ProductUpdate(**bad)
    assert schemas.ProductUpdate(description=None).model_fields_set == {"description"}
    with pytest.raises(ValidationError):
        schemas.ProductListResponse(items=[], total=-1)


def test_resource_response_excludes_sensitive_fields(project: Path) -> None:
    invoke("make:resource", "Product")
    schemas = load_module(project / "app/schemas/product.py", "generated_product_schemas2")
    from datetime import datetime, timezone
    from types import SimpleNamespace

    now = datetime.now(timezone.utc)
    obj = SimpleNamespace(
        id=1, name="n", description=None, created_at=now, updated_at=now,
        password_hash="$argon2id$secret", password="x", token="t",
    )
    dumped = schemas.ProductResponse.model_validate(obj).model_dump()
    assert set(dumped) == {"id", "name", "description", "created_at", "updated_at"}
    assert not any(k for k in schemas.ProductResponse.model_fields if "password" in k or "hash" in k or "token" in k)
    assert not any(k for k in schemas.ProductCreate.model_fields if "password" in k or "hash" in k)


def test_resource_duplicate_force_and_invalid_names(project: Path) -> None:
    assert invoke("make:resource", "Product").exit_code == 0
    path = project / "app/schemas/product.py"
    path.write_text("# mine\n")
    assert invoke("make:resource", "product").exit_code == 1 and path.read_text() == "# mine\n"
    assert invoke("make:resource", "Product", "-f").exit_code == 0 and "ProductCreate" in path.read_text()
    for bad in ("../x", "a b!", "def", ""):
        assert invoke("make:resource", bad).exit_code == 2


def test_existing_user_schema_is_protected_from_resource_generation(project: Path) -> None:
    (project / "app/schemas").mkdir(parents=True)
    (project / "app/schemas/user.py").write_text("# real user schemas\n")
    assert invoke("make:resource", "User").exit_code == 1
    assert (project / "app/schemas/user.py").read_text() == "# real user schemas\n"


# ---- make:middleware --------------------------------------------------------------------


def test_middleware_structure_and_package_init(project: Path) -> None:
    result = invoke("make:middleware", "RequestLogger")
    assert result.exit_code == 0 and "app/middleware/request_logger.py" in result.output
    tree = compiles(project / "app/middleware/request_logger.py")
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef))
    assert cls.name == "RequestLoggerMiddleware"
    methods = {n.name: n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    assert isinstance(methods["__call__"], ast.AsyncFunctionDef) and "__init__" in methods
    assert "ASGIApp" in ast.unparse(methods["__init__"].args)
    assert (project / "app/middleware/__init__.py").is_file()


def test_middleware_name_variants_map_to_one_file_and_duplicates_blocked(project: Path) -> None:
    assert invoke("make:middleware", "RequestLoggerMiddleware").exit_code == 0
    path = project / "app/middleware/request_logger.py"
    path.write_text("# mine\n")
    assert invoke("make:middleware", "request-logger").exit_code == 1
    assert path.read_text() == "# mine\n"


def test_middleware_existing_package_init_is_not_touched(project: Path) -> None:
    (project / "app/middleware").mkdir()
    init = project / "app/middleware/__init__.py"
    init.write_text('"""mine"""\n')
    invoke("make:middleware", "Timer")
    assert init.read_text() == '"""mine"""\n'


def test_generated_middleware_works_and_is_not_registered(project: Path) -> None:
    invoke("make:middleware", "RequestLogger")
    module = load_module(project / "app/middleware/request_logger.py", "generated_mw")
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route
    from starlette.testclient import TestClient

    app = Starlette(routes=[Route("/", lambda request: PlainTextResponse("hi"))])
    app.add_middleware(module.RequestLoggerMiddleware)
    response = TestClient(app).get("/?token=secret")
    assert response.status_code == 200 and response.headers["x-requestlogger"] == "handled"

    registry_source = (REAL_ROOT / "src/fastapi_modular_framework/core/middleware.py").read_text()
    assert "request_logger" not in registry_source  # never auto-registered


# ---- make:provider ----------------------------------------------------------------------


def test_provider_has_lifecycle_methods_and_follows_architecture(project: Path) -> None:
    result = invoke("make:provider", "PaymentProvider")
    assert result.exit_code == 0 and "app/providers/payment.py" in result.output
    tree = compiles(project / "app/providers/payment.py")
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef))
    assert cls.name == "PaymentServiceProvider"
    assert [ast.unparse(b) for b in cls.bases] == ["ServiceProvider"]
    assert {"register", "boot", "shutdown"} <= {n.name for n in cls.body if isinstance(n, ast.FunctionDef)}
    assert "from fastapi_modular_framework.framework.provider import ServiceProvider" in (project / "app/providers/payment.py").read_text()


@pytest.mark.parametrize("name", ["Payment", "PaymentProvider", "PaymentServiceProvider", "payment_provider"])
def test_provider_name_variants(project: Path, name: str) -> None:
    assert invoke("make:provider", name).exit_code == 0
    assert (project / "app/providers/payment.py").is_file()
    assert "class PaymentServiceProvider(" in (project / "app/providers/payment.py").read_text()


def test_provider_duplicate_protection(project: Path) -> None:
    invoke("make:provider", "Payment")
    path = project / "app/providers/payment.py"
    path.write_text("# mine\n")
    assert invoke("make:provider", "PaymentProvider").exit_code == 1 and path.read_text() == "# mine\n"


def test_generated_provider_runs_in_the_real_lifecycle(project: Path) -> None:
    invoke("make:provider", "Payment")
    module = load_module(project / "app/providers/payment.py", "generated_provider")
    from fastapi import FastAPI

    from fastapi_modular_framework.framework.container import Container
    from fastapi_modular_framework.framework.provider import ProviderRegistry

    class Wired(module.PaymentServiceProvider):
        def register(self) -> None:
            self.container.instance("gateway", "stripe")

    app, container = FastAPI(), Container()
    registry = ProviderRegistry()
    from tests.helpers import make_settings

    registry.add(Wired(app, container, make_settings()))
    registry.register_all()
    registry.boot_all()
    registry.shutdown_all()
    assert container.resolve("gateway") == "stripe"
    # the untouched generated provider is a valid no-op provider too
    plain = ProviderRegistry()
    plain.add(module.PaymentServiceProvider(FastAPI(), Container(), make_settings()))
    plain.register_all(); plain.boot_all(); plain.shutdown_all()


def test_provider_is_not_auto_registered() -> None:
    from fastapi_modular_framework.providers import PROVIDERS

    names = [p.__name__ for p in PROVIDERS]
    assert "PaymentServiceProvider" not in names  # generated providers are never registered
    assert names[:3] == ["CoreServiceProvider", "DatabaseServiceProvider", "AuthenticationServiceProvider"]


# ---- make:command -----------------------------------------------------------------------


def test_command_generation_follows_registry_conventions(project: Path) -> None:
    result = invoke("make:command", "SendReport")
    assert result.exit_code == 0 and "app/cli/commands/send_report.py" in result.output
    tree = compiles(project / "app/cli/commands/send_report.py")
    names = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    assert "send_report" in names
    source = (project / "app/cli/commands/send_report.py").read_text()
    assert "SPEC = CommandSpec(" in source and 'name="send:report"' in source
    assert "typer.Argument" in source and "typer.Option" in source and "help=" in source


def test_generated_command_can_be_registered_and_run(project: Path) -> None:
    invoke("make:command", "SendReport")
    module = load_module(project / "app/cli/commands/send_report.py", "generated_cmd")
    assert isinstance(module.SPEC, CommandSpec) and module.SPEC.name == "send:report"
    import typer

    cli = typer.Typer(rich_markup_mode=None)
    cli.command("noop")(lambda: None)  # a lone command would collapse the sub-command name
    register_commands(cli, (module.SPEC,))
    ok = runner.invoke(cli, ["send:report", "weekly"])
    assert ok.exit_code == 0 and "send:report finished for weekly" in ok.output
    dry = runner.invoke(cli, ["send:report", "weekly", "--dry-run"])
    assert "[dry run]" in dry.output
    assert runner.invoke(cli, ["send:report"]).exit_code == 2  # missing required argument


def test_command_name_derivation_and_duplicates(project: Path) -> None:
    assert invoke("make:command", "Cleanup").exit_code == 0
    assert 'name="cleanup"' in (project / "app/cli/commands/cleanup.py").read_text()
    assert invoke("make:command", "ProcessUserReportsCommand").exit_code == 0
    assert 'name="process:user_reports"' in (project / "app/cli/commands/process_user_reports.py").read_text()
    path = project / "app/cli/commands/cleanup.py"
    path.write_text("# mine\n")
    assert invoke("make:command", "Cleanup").exit_code == 1 and path.read_text() == "# mine\n"


def test_generator_does_not_modify_the_registry() -> None:
    names = [s.display_name for s in get_command_specs()]
    assert "send:report" not in names


# ---- interactive menu -----------------------------------------------------------------------


@pytest.fixture
def tty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(make_menu, "stdin_is_interactive", lambda: True)


def test_menu_lists_nine_options_in_order() -> None:
    assert [t.label for t in MAKE_TARGETS] == [
        "Controller", "Model", "Service", "Repository", "CRUD Module",
        "Resource", "Middleware", "Service Provider", "Custom Command",
    ]


def test_menu_valid_numeric_selection(project: Path, tty: None) -> None:
    result = invoke("make", input="5\nWidget\n")
    assert result.exit_code == 0, result.output
    assert "What would you like to generate?" in result.output and "CRUD Module" in result.output
    assert (project / "app/api/routes/widgets.py").is_file()


@pytest.mark.parametrize(("answer", "expected"), [("2", "app/models/gadget.py"), ("model", "app/models/gadget.py"), ("  Service Provider ", "app/providers/gadget.py")])
def test_menu_selection_by_number_or_name(project: Path, tty: None, answer: str, expected: str) -> None:
    result = invoke("make", input=f"{answer}\nGadget\n")
    assert result.exit_code == 0, result.output
    assert (project / expected).is_file()


def test_menu_invalid_then_valid_selection(project: Path, tty: None) -> None:
    result = invoke("make", input="99\nabc\n3\nThing\n")
    assert result.exit_code == 0
    assert result.output.count("Invalid selection") == 2
    assert (project / "app/services/thing_service.py").is_file()


def test_menu_gives_up_after_repeated_invalid_input(project: Path, tty: None) -> None:
    result = invoke("make", input="x\ny\nz\n")
    assert result.exit_code == 2 and "Too many invalid selections" in result.output
    assert not (project / "app/models").exists()


def test_menu_invalid_name_is_reported_safely(project: Path, tty: None) -> None:
    result = invoke("make", input="2\n../evil\n")
    assert result.exit_code == 2 and "Invalid name" in result.output
    assert "Traceback" not in result.output


def test_menu_non_interactive_does_not_hang_and_explains(project: Path) -> None:
    result = invoke("make")  # CliRunner stdin is not a terminal
    assert result.exit_code == 2
    assert "needs a terminal" in result.output and "make:crud" in result.output
    assert not list((project / "app").iterdir())


def test_menu_scriptable_form_works_without_a_terminal(project: Path) -> None:
    result = invoke("make", "crud", "Widget")
    assert result.exit_code == 0 and (project / "app/models/widget.py").is_file()
    assert invoke("make", "nonsense", "Widget").exit_code == 2
    assert invoke("make", "model").exit_code == 2  # name missing, no terminal


def test_menu_type_given_name_prompted(project: Path, tty: None) -> None:
    result = invoke("make", "model", input="Gizmo\n")
    assert result.exit_code == 0 and (project / "app/models/gizmo.py").is_file()


def test_menu_ctrl_c_is_graceful(project: Path, tty: None, monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted(*args: object, **kwargs: object) -> str:
        raise KeyboardInterrupt

    monkeypatch.setattr(make_menu.typer, "prompt", interrupted)
    result = invoke("make")
    assert result.exit_code == 130
    assert "Cancelled" in result.output and "Traceback" not in result.output
    assert not (project / "app/models").exists()


def test_menu_eof_is_treated_as_cancel(project: Path, tty: None) -> None:
    result = invoke("make", input="")
    assert result.exit_code == 130 and "Cancelled" in result.output


def test_menu_force_flag_overwrites(project: Path, tty: None) -> None:
    invoke("make:model", "Gizmo")
    (project / "app/models/gizmo.py").write_text("# edited\n")
    assert invoke("make", input="2\nGizmo\n").exit_code == 1
    assert invoke("make", "--force", input="2\nGizmo\n").exit_code == 0
    assert "edited" not in (project / "app/models/gizmo.py").read_text()


def test_find_target_edge_cases() -> None:
    assert find_target("0") is None and find_target("10") is None and find_target("") is None
    assert find_target("CRUD").key == "crud"  # type: ignore[union-attr]
    assert find_target("1").key == "controller"  # type: ignore[union-attr]


def test_existing_commands_unaffected_by_menu() -> None:
    out = invoke("--help").output
    for name in ("make:model", "make:crud", "make:resource", "make:middleware", "make:provider", "make:command", "health"):
        assert name in out
    assert invoke("version").exit_code == 0


# ---- health -------------------------------------------------------------------------------------


@pytest.fixture
def healthy_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Callable[[], Path], None, None]:
    root = copy_project(tmp_path / "proj")
    monkeypatch.chdir(root)
    # the health checks inspect the framework package: point them at this project's private copy
    monkeypatch.setattr(health_service, "framework_package_dir", lambda: root / "fastapi_modular_framework")

    def use_database(url: str) -> None:
        monkeypatch.setenv("DATABASE_URL", url)
        app_config.get_settings.cache_clear()
        app_config.settings = app_config.get_settings()

    use_database(f"sqlite:///{root / 'health.db'}")
    use_database.__dict__["fn"] = use_database  # keep reference alive for tests
    monkeypatch.use_database = use_database  # type: ignore[attr-defined]
    yield lambda: root
    monkeypatch.undo()
    app_config.get_settings.cache_clear()
    app_config.settings = app_config.get_settings()


def set_db(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.use_database(url)  # type: ignore[attr-defined]


def test_health_reports_healthy_project(healthy_project, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    (healthy_project() / ".env").write_text("# placeholder so the missing-.env warning does not apply\n")
    assert invoke("migrate").exit_code == 0
    logging.getLogger().handlers.clear()  # alembic's fileConfig handler points at the closed runner stream
    result = invoke("health")
    assert result.exit_code == 0, result.output
    for name in ("Python Environment", "Configuration", "Project Structure", "Framework Components",
                 "Database Connection", "Alembic Configuration", "Migration Status"):
        assert f"[OK] {name}" in result.output
    assert "Overall Status: HEALTHY" in result.output


def test_health_pending_migrations_degraded_but_exit_zero(healthy_project) -> None:  # type: ignore[no-untyped-def]
    result = invoke("health")
    assert result.exit_code == 0
    assert "[WARN] Migration Status" in result.output and "Overall Status: DEGRADED" in result.output


def test_health_database_unavailable_fails(healthy_project, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    set_db(monkeypatch, "sqlite:////nonexistent/dir/x.db")
    result = invoke("health")
    assert result.exit_code == 1
    assert "[FAIL] Database Connection" in result.output and "Overall Status: UNHEALTHY" in result.output
    assert "[SKIP] Migration Status" in result.output
    assert "nonexistent" not in result.output and "Traceback" not in result.output


def test_health_invalid_configuration_never_echoes_values(healthy_project, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("LOG_LEVEL", "LOUD-VALUE")
    monkeypatch.setenv("JWT_SECRET_KEY", "short-secret-xyz")
    app_config.get_settings.cache_clear()
    result = invoke("health")
    assert result.exit_code == 1
    assert "[FAIL] Configuration - Invalid configuration for: JWT_SECRET_KEY, LOG_LEVEL." in result.output
    assert "[SKIP] Database Connection" in result.output
    assert "LOUD-VALUE" not in result.output and "short-secret-xyz" not in result.output


def test_health_missing_alembic_configuration(healthy_project) -> None:  # type: ignore[no-untyped-def]
    (healthy_project() / "alembic.ini").unlink()
    result = invoke("health")
    # no alembic.ini: the migrations bundled with the installed framework are used (the normal case for projects)
    assert "[OK] Alembic Configuration" in result.output and "7 migration(s)" in result.output


def test_health_missing_project_directory(healthy_project) -> None:  # type: ignore[no-untyped-def]
    shutil.rmtree(healthy_project() / "fastapi_modular_framework/services")
    result = invoke("health")
    assert result.exit_code == 1
    assert "[FAIL] Project Structure - Missing directories: fastapi_modular_framework/services." in result.output


def test_health_missing_framework_component(healthy_project) -> None:  # type: ignore[no-untyped-def]
    (healthy_project() / "fastapi_modular_framework/framework/container.py").unlink()
    result = invoke("health")
    assert result.exit_code == 1
    assert "[FAIL] Framework Components - Missing files: fastapi_modular_framework/framework/container.py." in result.output


def test_health_python_version_too_old(healthy_project, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(sys, "version_info", (3, 10, 0, "final", 0))
    result = invoke("health")
    assert result.exit_code == 1 and "3.10.0 found; 3.12+ required" in result.output


def test_health_redacts_credentials(healthy_project, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    set_db(monkeypatch, "postgresql+psycopg://appuser:SuperSecret99@127.0.0.1:1/appdb")
    result = invoke("health")
    assert result.exit_code == 1
    for leaked in ("SuperSecret99", "appuser", "appdb", "127.0.0.1", "postgresql+psycopg://"):
        assert leaked not in result.output


def test_health_missing_database_driver_is_safe(healthy_project, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setitem(sys.modules, "psycopg", None)
    set_db(monkeypatch, "postgresql+psycopg://appuser:SuperSecret99@127.0.0.1:1/appdb")
    result = invoke("health")
    assert result.exit_code == 1 and "driver" in result.output
    assert "SuperSecret99" not in result.output and "Traceback" not in result.output


def test_health_unexpected_check_error_is_contained(healthy_project, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    def explode(self: HealthChecker) -> None:
        raise RuntimeError("secret detail password=hunter2")

    monkeypatch.setattr(HealthChecker, "check_structure", explode)
    result = invoke("health")
    assert result.exit_code == 1
    assert "Unexpected error (RuntimeError)" in result.output
    assert "hunter2" not in result.output
    assert "[OK] Python Environment" in result.output  # other checks still ran


def test_health_is_read_only(healthy_project, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    root = healthy_project()
    (root / ".env").write_text("# placeholder\n")
    db = root / "health.db"
    assert invoke("migrate").exit_code == 0
    logging.getLogger().handlers.clear()
    before = db.read_bytes()
    versions_before = sorted(p.name for p in (root / "alembic/versions").glob("*.py"))

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("health must not run migrations")

    for name in ("upgrade", "downgrade", "revision"):
        monkeypatch.setattr(f"fastapi_modular_framework.cli.services.migrations.command.{name}", forbidden)
    assert invoke("health").exit_code == 0
    assert db.read_bytes() == before
    assert sorted(p.name for p in (root / "alembic/versions").glob("*.py")) == versions_before


def test_health_on_fresh_database_creates_no_tables(healthy_project) -> None:  # type: ignore[no-untyped-def]
    db = healthy_project() / "health.db"
    invoke("health")
    if db.exists():
        with sqlite3.connect(db) as conn:
            assert conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0


def test_health_checker_report_logic() -> None:
    from fastapi_modular_framework.cli.services.health import CheckResult, HealthReport

    ok = CheckResult("a", Status.OK)
    assert HealthReport((ok,)).overall == "HEALTHY"
    assert HealthReport((ok, CheckResult("b", Status.WARN))).overall == "DEGRADED"
    assert HealthReport((ok, CheckResult("b", Status.FAIL))).healthy is False
    assert "fastapi_modular_framework/framework" in REQUIRED_DIRECTORIES


def test_phase3_tests_left_real_project_untouched() -> None:
    for rel in (*CRUD_FILES, "app/middleware", "app/providers/payment.py", "app/cli/commands/send_report.py"):
        assert not (REAL_ROOT / rel).exists(), rel
