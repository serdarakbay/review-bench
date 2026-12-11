@"%CD%\.venv\Scripts\python.exe" -x "%~f0" %* & exit /b
# Run from the review-bench folder: the line above starts its .venv Python on the rest of this file.
import os, sys
sys.path.insert(0, os.getcwd())
from reviewbench.relate_ext import main
main()
