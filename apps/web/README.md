# Web application

This Next.js application provides the research overview described in the [project README](../../README.md). It reads local corpus status through the same-origin `/api/status` route and the loopback Go API. The interface reports unavailable status when the local API is not running.

From the repository root, install dependencies with `make setup`, then start the API and frontend in separate terminals with `make api` and `make dev`. Run frontend checks with `make web-test`; `make build` includes a production frontend build.
