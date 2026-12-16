"""Opções das sessões do ONNX Runtime criadas por app/ai/runtime.py."""
import numpy as np


def _modelo(path):
    import onnx
    from onnx import TensorProto, helper

    nodes = [helper.make_node("GlobalAveragePool", ["x"], ["g"]), helper.make_node("Flatten", ["g"], ["y"], axis=1)]
    graph = helper.make_graph(nodes, "mini", [helper.make_tensor_value_info("x", TensorProto.FLOAT, ["N", 3, 8, 8])],
                              [helper.make_tensor_value_info("y", TensorProto.FLOAT, ["N", 3])])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
    model.ir_version = 8
    onnx.save(model, str(path))


def test_sessao_no_processador_sem_padrao_de_memoria(tmp_path, monkeypatch):
    """No processador, sem o "padrão de memória": com ele, cada tamanho de lote já visto deixa a memória da sessão
    no maior (yolox_s em lote de 4: 547 MB contra 356 MB sem ele, com a mesma velocidade)."""
    from app import config
    from app.ai import runtime

    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    _modelo(tmp_path / "mini.onnx")
    for cpu_only in (True, False):
        monkeypatch.setattr(runtime, "providers", lambda: ["CPUExecutionProvider"])
        s = runtime.session("mini.onnx", cpu_only=cpu_only, threads=1)
        assert s.get_providers()[0] == "CPUExecutionProvider"
        assert s.get_session_options().enable_mem_pattern is False
        for lote in (1, 4, 2):  # lotes de tamanhos diferentes continuam funcionando
            out = s.run(None, {"x": np.ones((lote, 3, 8, 8), np.float32)})[0]
            assert out.shape == (lote, 3) and np.allclose(out, 1.0)
