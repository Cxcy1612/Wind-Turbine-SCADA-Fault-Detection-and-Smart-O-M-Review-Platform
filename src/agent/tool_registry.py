"""只读工具白名单。对外只开放任务参数，禁止上传事件对象、权限标记或任意文件路径。"""
from copy import deepcopy
from dataclasses import dataclass
from typing import Callable

from jsonschema import Draft202012Validator
from .. import tools
from ..evidence.validators import identifier


@dataclass(frozen=True)
class ToolSpec:
    tool_name: str
    description: str
    input_schema: dict
    output_schema: dict
    required_parameters: tuple[str,...]
    optional_parameters: tuple[str,...]
    handler: Callable
    timeout: float = 60.
    read_only: bool = True

    def function_schema(self) -> dict:
        """只导出可序列化的函数描述，调用仍须通过执行器。"""
        return {"type":"function", "function":{"name":self.tool_name, "description":self.description,
                                             "parameters":deepcopy(self.input_schema)}}

    def normalize(self, arguments: dict) -> dict:
        if not isinstance(arguments,dict):
            raise ValueError
        args = {k: " ".join(v.split()) if isinstance(v,str) else v for k,v in arguments.items()}
        if "event_id" in args:
            args["event_id"] = identifier(args["event_id"])
        if isinstance(args.get("sensor"),str):
            args["sensor"] = args["sensor"].lower()
        if "top_k" in self.optional_parameters:
            args.setdefault("top_k",5)
        if "mode" in self.optional_parameters:
            args.setdefault("mode","auto")
        if "top_k" in args and type(args["top_k"]) is not int:
            raise ValueError
        if not Draft202012Validator(self.input_schema).is_valid(args):
            raise ValueError
        return args


def obj(properties: dict, *optional, strict=False) -> dict:
    return {"type":"object", "properties":properties,
            "required":[k for k in properties if k not in optional], "additionalProperties":not strict}


TEXT = {"type":"string","minLength":1}
FLAG = {"type":"boolean"}
NUMBER = {"type":"number"}
ID = {"type":"string","pattern":"^[0-9]{1,18}$"}
META = dict(event_id=ID, farm_id=TEXT, asset_id=TEXT, analysis_window=obj(dict(start=TEXT,end=TEXT)),
            evidence_source={"type":"object","minProperties":1,"additionalProperties":TEXT})
BLOCKS = dict(
    offline_prediction=obj(dict(final_status=TEXT,anomaly_vote_fraction=NUMBER,mean_anomaly_probability=NUMBER)),
    streaming_detection=obj(dict(related_episode_count=NUMBER,full_replay_episode_count=NUMBER,
                                 meaningful_detected=FLAG,episodes={"type":"array"})),
    early_warning=obj(dict(evidence_available=FLAG,pre_window_warning_detected=FLAG,
                           total_pre_window_warning_hours=NUMBER,earliest_lead_time_days={"type":["number","null"]})),
    sensor_evidence=obj(dict(top_sensors={"type":"array","items":obj(dict(feature=TEXT,
                mean_reconstruction_error=NUMBER,physical_description=TEXT))})),
    fusion_result=obj(dict(integrated_final_status={"enum":["normal","anomaly","review_required"]},
                           three_source_relationship=TEXT,three_source_explanation=TEXT)))
SEARCH = {"search_knowledge_base","search_sensor_knowledge","search_historical_cases"}


def registry() -> dict[str,ToolSpec]:
    """按实际 Phase 1 和 Phase 3.5 接口注册，绝不根据请求动态查找 Python 属性。"""
    specs = {}
    def register(fn, props, result, optional=()):
        name = fn.__name__
        schema = obj(props,*optional,strict=True)
        specs[name] = ToolSpec(name,fn.__doc__ or name,schema,result,tuple(schema["required"]),optional,fn)

    for fn, block in ((tools.get_event_metadata,None),(tools.get_offline_prediction,"offline_prediction"),
                      (tools.get_streaming_episodes,"streaming_detection"),(tools.get_early_warning,"early_warning"),
                      (tools.get_sensor_errors,"sensor_evidence"),(tools.get_fusion_result,"fusion_result"),
                      (tools.get_event_evidence,"all")):
        fields = BLOCKS if block=="all" else ({block:BLOCKS[block]} if block else {})
        props = {"event_id":ID}
        if block=="sensor_evidence":
            props["top_k"] = {"type":"integer","minimum":1,"maximum":100}
        register(fn,props,obj({**META,**fields}),("top_k",) if "top_k" in props else ())
    register(tools.get_sensor_description,
             {"sensor":{"type":"string","pattern":r"^(sensor|power|reactive_power|wind_speed)_\d+(_(avg|std|min|max))?$"}},
             obj(dict(base_signal=TEXT,physical_description=TEXT,unit={"type":["string","null"]},
                      statistics_type=TEXT,evidence_source=META["evidence_source"])))
    for fn in (tools.search_knowledge_base,tools.search_sensor_knowledge,tools.search_historical_cases):
        props = dict(query={**TEXT,"maxLength":2048},top_k={"type":"integer","minimum":1,"maximum":20},
                     mode={"enum":["auto","bm25","dense","hybrid"]})
        if fn is tools.search_historical_cases:
            props["event_id"] = ID
        register(fn,props,{"type":"array","items":obj(dict(doc_id=TEXT,chunk_id=TEXT,source=TEXT,
                   source_type=TEXT,content=TEXT,score=NUMBER))},("top_k","mode"))
    return specs
