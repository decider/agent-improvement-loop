"""tau2-bench's built-in text agent as an improveloop Product (airline domain).

Importing this package does not import tau2: tau2 reads its data folder at
import time, so the product points it at the pinned data first.
"""

from .product import Tau2Product, split_for

__all__ = ["Tau2Product", "split_for"]
