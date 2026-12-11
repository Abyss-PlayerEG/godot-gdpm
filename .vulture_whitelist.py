# Vulture whitelist for click callback parameters
# These are expected by click but not always used in the function body

# Click callback parameters
_
as_json
check
custom_path
dev
export
force
frozen
install_path
limit
no_cache
no_sync
outdated
plugin_slug
plugins
recursive
search
show_all
sort
strict

# Click context and formatter (used in format_help override)
ctx
formatter

# Future use
as_plugin
addon_name

# Protocol interface methods (declared contract, no call sites yet)
has
install
installed_version

# Click command registration (bound via @group.command decorator)
cache_info
cache_clean

# Click help rendering (invoked by click framework by name)
format_help
short_help

# pytest fixtures (resolved by name by pytest, not referenced in code)
_hermetic_language
_reset_language_cache

# BaseHTTPRequestHandler / socketserver hooks (dispatched by name)
log_message
do_HEAD
do_GET
request_queue_size
close_connection

# Test double stores the future for realism but never reads it back
_fut

# dataclass fields: persisted round-trip or documented legacy compat
downloaded_at
godot_path
