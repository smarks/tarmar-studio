"""``runserver`` with room for every connection a busy moment brings (#479).

Django's development server listens with a queue of ten
(``django.core.servers.basehttp.WSGIServer.request_queue_size``). On macOS a
connection that finds the queue full is reset at once, and the browser reports
``net::ERR_CONNECTION_REFUSED``. Two Playwright workers each open several
connections per page, and on a heavily loaded machine the server's accepting
thread can wait seconds for the processor, so the queue filled and tests
failed in a fifth of a second each on a server that was up the whole time.
The queue here is the system's own limit, ``socket.SOMAXCONN``, and a
connection waits in it until the server is scheduled again.

``./run dev`` serves with this command, as Playwright's web server does
(``playwright.config.js``); ``runserver`` itself is unchanged. Production
serves with gunicorn, whose queue is its own (``tarmar.service.template``).
"""

from __future__ import annotations

import socket

from django.contrib.staticfiles.management.commands.runserver import (
    Command as StaticfilesRunserverCommand,
)
from django.core.servers.basehttp import WSGIServer


class QueuedWSGIServer(WSGIServer):
    """The development server, listening with the system's longest queue."""

    request_queue_size = socket.SOMAXCONN


class Command(StaticfilesRunserverCommand):
    help = (
        "Start the development server, as runserver does, with room in its "
        "queue for every connection a busy moment brings."
    )
    server_cls = QueuedWSGIServer
