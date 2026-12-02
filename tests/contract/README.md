# tests/contract

**Purpose:** Port contract tests. These check that any implementation of a port behaves as the interface promises.

**Should contain:** one test suite per port (source, sink, state, secrets, config, LLM client, and so on), parameterised over every adapter.

**Rule:** a new adapter is only accepted once it passes the suite for the port it implements.
