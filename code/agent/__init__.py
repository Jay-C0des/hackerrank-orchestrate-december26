"""Campaign allocation agent package.

Modules are intentionally separated by responsibility:

``config``        paths, output contract, bounds
``security``      validation and sanitization of untrusted input
``db``            read-only, parameterized SQLite access
``retrieval``     case-scoped queries bounded by ``as_of``
``metrics``       settled / pending / unusable rules and ratio math
``evidence``      per-case evidence bundle
``planner``       allocation strategy (TODO stubs)
``output_writer`` contract validation and CSV writing
"""
