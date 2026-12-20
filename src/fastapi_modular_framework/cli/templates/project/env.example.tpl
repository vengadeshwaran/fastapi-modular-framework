# {{ title }} - copy to .env and adjust. Never commit .env or put secrets in this file.
ENVIRONMENT=development
APP_NAME={{ title }}
APP_VERSION=0.1.0
DEBUG=False
API_PREFIX=/api/v1
# ENABLE_DOCS: unset = docs on, except in production (where they are off). Set true/false to override.
# ENABLE_DOCS=false
LOG_LEVEL=INFO

# Framework modules chosen at project creation (core is implicit; [] / ["core"] = core only).
# A module's required dependencies must be listed too (auth needs database).
FRAMEWORK_MODULES={{ modules_json }}
{{ env_modules }}