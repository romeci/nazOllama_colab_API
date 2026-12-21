import os
import subprocess

tag = "local:Huihui-Qwen3.8-27B-Coder390-EfficientThink-abliterated-IQ3_S1"
ctx = os.environ.get("CTX", "24576")
open("/content/Modelfile.ctx", "w").write("FROM /content/model.gguf\nPARAMETER num_ctx %s\n" % ctx)
r = subprocess.run(["ollama", "create", tag, "-f", "/content/Modelfile.ctx"],
                   capture_output=True, text=True)
print("create rc", r.returncode, r.stderr[-200:])
