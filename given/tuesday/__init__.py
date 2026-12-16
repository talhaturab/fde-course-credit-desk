"""Tuesday's finished agent, given on Wednesday so nobody starts the day without one.

- Make it your own code:  docker compose exec app python -m given.tuesday.adopt

Two faults found in Tuesday's review are fixed in this copy: a submit_assessment sent
beside other calls is no longer run (the model is told to send it alone), and given/llm.py
now counts the cost of a reply that had to be repaired.
"""
