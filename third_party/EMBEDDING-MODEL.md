# Default semantic embedding model

The backend uses FastEmbed to load the quantized ONNX conversion:
[Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q](https://huggingface.co/Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q),
from [sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2).
Both model cards specify Apache-2.0. See [full license](APACHE-2.0.txt).
DhruboBid AI does not alter the model weights. The distribution container
includes the downloaded model, with license terms separate from the MIT
application. The source repository does not contain those weights.
