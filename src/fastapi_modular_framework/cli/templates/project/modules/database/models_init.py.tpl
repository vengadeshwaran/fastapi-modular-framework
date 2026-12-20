"""{{ title }} database models (project-owned).

The framework owns the engine, the session factory (``fastapi_modular_framework.database``) and the declarative ``Base``. Define this
project's tables on that ``Base`` so they share its metadata::

    from sqlalchemy import String
    from sqlalchemy.orm import Mapped, mapped_column

    from fastapi_modular_framework.database.base import Base


    class Product(Base):
        __tablename__ = "products"

        id: Mapped[int] = mapped_column(primary_key=True)
        title: Mapped[str] = mapped_column(String(200))

Migrations: ``python manage.py make:migration create_products`` autogenerates a revision for the models of this package into the
project's own ``migrations/`` directory, and ``python manage.py migrate`` applies it after the framework's migrations. Every module
inside this package is discovered automatically, so importing it here is optional; importing it keeps the class available to the
running application (for example for string-based ``relationship()`` targets). ``make:model`` appends its import below.
"""

# fastapi-modular: managed model imports (make:model appends below this line)
