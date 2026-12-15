"""출력을 로그 파일로 돌려서 다른 스크립트를 실행한다. 노드의 C:\\qa-test\\agent\\runner.py에 둔다.

    pythonw runner.py <로그 파일> <스크립트> [스크립트 인자...]

pythonw는 콘솔 창이 없어 print와 오류가 사라진다. 예약 작업으로 띄운 실행기의 출력과 예외를
로그 파일에 남기려고 쓴다. node/session.ps1이 이 로그에서 진행 상황과 오류를 읽는다.
"""
import runpy, sys, traceback
log = open(sys.argv[1], "w", encoding="utf-8", buffering=1)
sys.stdout = sys.stderr = log
sys.argv = sys.argv[2:]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
except SystemExit as e:
    print(f"exit: {e.code}")
except BaseException:
    traceback.print_exc()
