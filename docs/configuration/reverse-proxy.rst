.. _sec-configuration-reverseproxy:

HTTP/2 in front of DecaPrint
============================

The web UI asks for dozens of endpoints at once: the boot sequence, the file
list, the settings panes and every active plugin. Over HTTP/1.1 a browser opens
at most six connections per origin, so the rest queue. A capture of a single
load on a real host showed about 30 seconds of cumulative queueing time.

HTTP/2 multiplexes those requests over one connection, which removes the queue
without changing the application. Tornado, the HTTP server underneath
DecaPrint, does not speak HTTP/2, so the protocol has to be terminated by a
reverse proxy.

.. note::

   Browsers only use HTTP/2 over TLS. A plain-HTTP proxy in front of the
   printer gives no benefit; terminate TLS at the proxy. See
   :ref:`the reverse proxy settings <sec-configuration>` for prefix and
   forwarding-header options when the UI is served below a path.

Caddy
-----

Caddy obtains a certificate and negotiates HTTP/2 automatically:

.. code-block:: text

   printer.example.com {
       reverse_proxy 127.0.0.1:5000
   }

Caddy passes WebSocket upgrades through ``reverse_proxy`` without extra
configuration, so ``/sockjs`` keeps working.

nginx
-----

.. code-block:: nginx

   map $http_upgrade $connection_upgrade {
       default upgrade;
       ''      close;
   }

   server {
       listen 443 ssl;
       http2 on;
       server_name printer.example.com;

       ssl_certificate     /etc/ssl/printer.crt;
       ssl_certificate_key /etc/ssl/printer.key;

       location / {
           proxy_pass http://127.0.0.1:5000;
           proxy_http_version 1.1;
           proxy_set_header Host $host;
           proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
           proxy_set_header X-Forwarded-Proto $scheme;
           proxy_set_header Upgrade $http_upgrade;
           proxy_set_header Connection $connection_upgrade;
           proxy_buffering off;
       }
   }

``proxy_buffering off`` matters for the SockJS stream and the webcam proxy: with
buffering on, events arrive in bursts instead of as they happen.

Keep the application reachable only through the proxy. DecaPrint trusts
forwarding headers only when ``server.reverseProxy`` is configured, and a direct
connection that bypasses the proxy defeats that.

Checking the result
-------------------

Open the UI, look at the Network panel of the browser's developer tools and add
the Protocol column. The document and the API responses should show ``h2``. From
a shell:

.. code-block:: bash

   curl -sI --http2 https://printer.example.com/ | head -n 1

A response line that says ``HTTP/2`` confirms the proxy, not the application,
is terminating the protocol.

Compression
-----------

DecaPrint gzip compresses compressible responses itself: the UI document, the
API's JSON payloads and text based static assets above 1 KiB. Every such
response carries ``Vary: Accept-Encoding``, and a conditional request is still
answered with ``304 Not Modified`` without a body; the ETag identifies the
entity, not the encoding.

Left uncompressed are responses where compression would not help or would be
unsafe: downloads (``Content-Disposition: attachment``), streamed responses and
event streams, byte ranges, bodies that are already encoded (the generated
webassets ship pre-compressed), responses that opt out with
``Cache-Control: no-transform``, and responses whose body contains the value of
a cookie the response sets. That last rule keeps the server from becoming a
compression side channel for session and CSRF tokens; both are delivered only
as cookies and read from the cookie jar, never rendered into a page.

If your reverse proxy already compresses, turn the application's compression
off to avoid doing the work twice:

.. code-block:: yaml

   server:
     compressResponses: false


What it does not fix
--------------------

HTTP/2 removes queueing, not work. A plugin endpoint that spends seconds in an
outbound request still holds a request open; the fix there is to answer from a
cache and refresh in the background. Use the ``Server-Timing`` header of a
response to see where the time went: ``app;dur`` is the handler, ``net;dur`` the
outbound calls it made.
