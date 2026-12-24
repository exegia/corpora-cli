"""Load Core's optional source comparison package only for commands that use it."""

from corpora_cli import ui


def source_reconcile():
    try:
        import corpora_reconcile
        import corpora_reconcile.docschema
    except ModuleNotFoundError as exc:
        if exc.name != "corpora_reconcile":
            raise
        raise ui.fail(
            "Install Core's source-reconcile package in the CLI environment "
            "or use the Corpora runtime bundle. In a developer checkout, run "
            "make core and uv pip install ./crates/corpora-core/packages/source-reconcile."
        ) from exc
    return corpora_reconcile
