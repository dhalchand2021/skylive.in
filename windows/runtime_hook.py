"""Generate machine-specific COM wrappers in memory, even in read-only bundles."""
import comtypes.client

comtypes.client.gen_dir = None
