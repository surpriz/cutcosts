"""Vault of third-party tokens (master plan, rule 7.3).

The only place that stores or reads a token given by a customer for another
service. Consumers call ``use_token``; nothing else ever returns a token.
See infra/vault/README.md for the master key.
"""
