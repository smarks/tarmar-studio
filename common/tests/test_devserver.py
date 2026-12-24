"""The development server queues a busy moment's connections (issue #479).

A Playwright run under heavy load had seven tests fail at once with
``net::ERR_CONNECTION_REFUSED`` on a server that was up the whole time: its
queue of ten was full while the accepting thread waited for the processor,
and macOS resets a connection that finds the queue full.
"""

import socket
from contextlib import ExitStack

from django.contrib.staticfiles.management.commands.runserver import (
    Command as StaticfilesRunserverCommand,
)
from django.core.management import get_commands
from django.core.servers.basehttp import WSGIRequestHandler
from django.test import SimpleTestCase

from common.management.commands.devserver import Command, QueuedWSGIServer

#: More connections at once than the default queue of ten holds: what two
#: browsers loading pages from a server that is not being scheduled send.
CONNECTIONS_AT_ONCE = 40
#: How long a connection may take to be queued; it is the kernel's work, so
#: anything near this is a refusal on Linux, where a full queue drops it.
CONNECT_SECONDS = 2


class QueuedServerTest(SimpleTestCase):
    def test_every_connection_is_queued_while_nothing_accepts_them(self):
        # Listening, as the server is from its start, and never accepting:
        # the server's thread waiting for the processor.
        server = QueuedWSGIServer(("127.0.0.1", 0), WSGIRequestHandler)
        self.addCleanup(server.server_close)
        address = server.server_address
        with ExitStack() as held:
            for _connection in range(CONNECTIONS_AT_ONCE):
                connection = held.enter_context(socket.socket())
                connection.settimeout(CONNECT_SECONDS)
                # A full queue resets this on macOS (ConnectionResetError)
                # and lets it time out on Linux; either fails the test.
                connection.connect(address)
        self.assertGreaterEqual(server.request_queue_size, CONNECTIONS_AT_ONCE)

    def test_the_command_is_runserver_with_the_queued_server(self):
        self.assertTrue(issubclass(Command, StaticfilesRunserverCommand))
        self.assertIs(Command.server_cls, QueuedWSGIServer)
        self.assertEqual(get_commands()["devserver"], "common")
