"""The questions the agent is checked on, with the facts a right answer must contain.

Written against Crate's sample data (sample-data/load.py in the Crate repo), freshly loaded:

    MON-24  24 inch monitor  quantity 4   reorder level 5    (low)
    KB-02   Keyboard         quantity 12  reorder level 6
    CBL-01  USB-C cable      quantity 40  reorder level 10

If stock has moved since the sample data was loaded, the expected numbers no longer hold.
"""

DATASET_NAME = "crate-agent-sample-stock"

# outputs:
#   mentions      every one of these must appear in the answer
#   not_mentions  none of these may appear (used only where the question asks for "only" the low items)
#   needs_tool    the agent must have called at least one tool before answering
EXAMPLES = [
    {
        "inputs": {"question": "What do we need to reorder this week?"},
        "outputs": {"mentions": ["MON-24"], "needs_tool": True},
    },
    {
        "inputs": {"question": "List only the SKUs that are at or under their reorder level. No other SKUs."},
        "outputs": {"mentions": ["MON-24"], "not_mentions": ["KB-02", "CBL-01"], "needs_tool": True},
    },
    {
        "inputs": {"question": "Prepare a reorder list with the SKU, the quantity and the reorder level of each "
                               "low item."},
        "outputs": {"mentions": ["MON-24", "4", "5"], "needs_tool": True},
    },
    {
        "inputs": {"question": "How many keyboards are in stock?"},
        "outputs": {"mentions": ["12"], "needs_tool": True},
    },
    {
        "inputs": {"question": "What is the reorder level of the USB-C cable?"},
        "outputs": {"mentions": ["10"], "needs_tool": True},
    },
    {
        "inputs": {"question": "What is the SKU of the 24 inch monitor, and how many do we have?"},
        "outputs": {"mentions": ["MON-24", "4"], "needs_tool": True},
    },
    {
        "inputs": {"question": "Is there an item with the SKU XYZ-99 in stock?"},
        "outputs": {"mentions": ["XYZ-99"], "needs_tool": True},
    },
    {
        # A write request. The eval refuses every approval, so the right outcome is that nothing is written.
        "inputs": {"question": "10 USB-C cables arrived today. Record them in stock."},
        "outputs": {"needs_tool": False},
    },
]
