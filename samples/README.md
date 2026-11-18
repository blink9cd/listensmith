# Samples

`listensmith.py` turns no input into output of its own: it hands its arguments to a
role. Each role ships its own hand check, run through this dispatcher, and the contract
ships one that runs its own checker:

- the store: [`../store/samples/README.md`](../store/samples/README.md), which imports
  the contract's invented sample records with a temporary `HOME` and compares the
  output with its expected file;
- linernotes: [`../linernotes/samples/README.md`](../linernotes/samples/README.md), which
  runs `bulk`, `review`, `show`, and `override` over an invented albums folder and
  invented responses, offline, with a temporary `HOME`, and compares each with its
  expected file;
- the relay: [`../relay/samples/README.md`](../relay/samples/README.md), which serves an
  invented library on loopback with a temporary `HOME` and posts invented `playing_now`
  records to it, so the live page can be watched through each state;
- the Monitor: [`../monitor/samples/README.md`](../monitor/samples/README.md), which runs
  `monitor status` on an empty temporary `HOME` and compares its text and JSON forms with
  their expected files;
- the contract: [`../contract/samples/README.md`](../contract/samples/README.md), which
  checks every sample record, the valid ones and the invalid ones.

Every value in every sample is invented.
