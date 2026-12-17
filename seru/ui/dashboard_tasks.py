"""Independent local dashboard queries; no network work occupies this pool."""
from concurrent.futures import ThreadPoolExecutor
from .library_data import open_repository
from .library_gi import GLib

WORKERS = ThreadPoolExecutor(max_workers=4, thread_name_prefix='SeruDashboard')


def dashboard_task(database_path, work, done):
    def run():
        try:
            with open_repository(database_path) as repository:
                result, error = work(repository), None
        except Exception as exc:
            result, error = None, str(exc)
        def deliver():
            done(result, error)
            return GLib.SOURCE_REMOVE
        GLib.idle_add(deliver)
    return WORKERS.submit(run)
