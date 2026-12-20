"""Operator tools for the dashboard's local detector directory.

These modules convert and register YOLO checkpoints that an administrator
supplies, so Model Management can offer more than the single approved artifact.
They are deliberately outside ``app/``: the business API must never import YOLO
or media runtimes (see ``scripts/check_architecture.py``).
"""
