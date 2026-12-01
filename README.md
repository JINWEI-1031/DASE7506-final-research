# DASE7506-final-research

[Read the paper](replication/manuscript.pdf) and [reproduce the results](replication/README.md).

The paper is revision 13 (8 main-text pages). The default replay uses archived model responses and timing records; it makes no API calls and requires no API key, model weights or paid services. Fresh inference and fresh host trials are separate procedures documented in the replication guide.

Run the replay from a clone.

~~~~sh
cd replication
python -B reproduce_paper.py
~~~~
