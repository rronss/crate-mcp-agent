import warnings

from langchain_core._api import LangChainBetaWarning

# langchain.mcp is marked beta and warns on import. We know: requirements.txt pins the exact version.
warnings.filterwarnings("ignore", category=LangChainBetaWarning)
