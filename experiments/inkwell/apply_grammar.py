"""Apply the experimental TLC grammar to EXACT Inkwell v0.1.3 source.

No upstream changes, no downloaded executable patches. Every source edit must
match once, otherwise stop. Run against a disposable pinned source checkout.
"""
from pathlib import Path
import argparse
import subprocess

REV="b262f85713fa67085b1a1ac1ca46f7b727eb762c"

def replace(text, old, new):
    if text.count(old)!=1:
        raise RuntimeError("Upstream source mismatch: "+old[:100])
    return text.replace(old,new,1)

def patch(root):
    actual=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
    if actual!=REV:
        raise RuntimeError("Unexpected Inkwell revision: "+actual)
    cli=root/"inkwell-cli/src"
    changes={}
    p=cli/"main.rs"
    changes[p]=replace(p.read_text(),"mod engine;","mod engine;\nmod tlc_goal_grammar;")
    p=cli/"engine.rs"
    s=p.read_text()
    s=replace(s,"use crate::chat_template::", "use crate::tlc_goal_grammar::GoalGrammar;\nuse std::collections::HashMap;\nuse crate::chat_template::")
    s=replace(s,"    pub chat_mode: bool,","    pub chat_mode: bool,\n    pub tlc_goal_grammar: bool,")
    s=replace(s,"            chat_mode: true,","            chat_mode: true,\n            tlc_goal_grammar: false,")
    s=replace(s,"        let mut cur_id = prompt_ids[prompt_len - 1];",'''        let mut grammar = GoalGrammar::default();
        // Decode the vocabulary once; cache the legal token mask per grammar
        // state. The fast path for ordinary chat remains untouched.
        let vocab = if params.tlc_goal_grammar {
            (0..self.tokenizer.n_tokens())
                .map(|id| {
                    if self.tokenizer.is_special_token(id) { None }
                    else { self.tokenizer.decode_bytes(id).ok() }
                }).collect::<Vec<_>>()
        } else { Vec::new() };
        let mut masks: HashMap<GoalGrammar, Vec<bool>> = HashMap::new();
        let mut cur_id = prompt_ids[prompt_len - 1];''')
    s=replace(s,"            let next_id = if fast_greedy {",'''            if params.tlc_goal_grammar && grammar.complete() {
                finish_reason = "stop";
                break;
            }
            let next_id = if params.tlc_goal_grammar {
                let mut logits = self.runner.step(cur_id, pos);
                apply_penalties(&mut logits, &recent, &penalties);
                let mask = masks.entry(grammar).or_insert_with(|| {
                    vocab.iter().map(|bytes| bytes.as_ref()
                        .and_then(|b| grammar.advance(b)).is_some()).collect()
                });
                if logits.len() != mask.len() {
                    self.runner.reset();
                    self.cached_ids.clear();
                    return Err("TLC grammar vocabulary mismatch".to_owned());
                }
                for (logit, allowed) in logits.iter_mut().zip(mask) {
                    if !*allowed || !logit.is_finite() { *logit=f32::NEG_INFINITY; }
                }
                if !logits.iter().any(|l| l.is_finite()) {
                    self.runner.reset();
                    self.cached_ids.clear();
                    return Err("TLC grammar has no legal token".to_owned());
                }
                let id = sampler.sample(&logits, &mut rng);
                let Some(next) = vocab.get(id as usize).and_then(|v|v.as_ref())
                    .and_then(|b| grammar.advance(b)) else {
                    self.runner.reset();
                    self.cached_ids.clear();
                    return Err("TLC sampler selected a rejected token".to_owned());
                };
                grammar=next;
                id
            } else if fast_greedy {''')
    s=replace(s,"        let rem_r = reasoning_dec.flush();",'''        if params.tlc_goal_grammar {
            if !grammar.complete() {
                self.runner.reset();
                self.cached_ids.clear();
                return Err("Incomplete TLC goal object".to_owned());
            }
            finish_reason = "stop";
        }
        let rem_r = reasoning_dec.flush();''')
    changes[p]=s
    p=root/"crates/inkwell-tokenizer/src/lib.rs"
    changes[p]=replace(p.read_text(),"    /// Encode text while recognizing",'''    /// Control tokens are never permitted inside constrained JSON content.
    pub fn is_special_token(&self, id: u32) -> bool {
        id == self.eos_id || self.special_tokens.iter().any(|(_, t)| *t == id)
    }

    /// Encode text while recognizing''')
    p=cli/"server.rs"
    s=p.read_text()
    s=replace(s,"    reasoning_effort: Option<String>,","    reasoning_effort: Option<String>,\n    #[serde(default)]\n    tlc_goal_grammar: bool,")
    s=replace(s,"    let msgs: Vec<ChatMessage>",'''    if req.tlc_goal_grammar && (effort != 0.0 || req.stream || req.stop.is_some()) {
        return write_error(stream, 400, "Bad Request", "TLC grammar requires non-streaming, effort none, and no custom stops");
    }
    let msgs: Vec<ChatMessage>''')
    s=replace(s,"        chat_mode: true,","        chat_mode: true,\n        tlc_goal_grammar: req.tlc_goal_grammar,")
    s=replace(s,"        chat_mode: false,","        chat_mode: false,\n        tlc_goal_grammar: false,")
    # Explicit response capability acknowledgement; stock servers silently ignore unknown fields.
    s=replace(s, '            "object": "chat.completion",', '            "object": "chat.completion",\n            "tlc_goal_grammar": req.tlc_goal_grammar,')
    changes[p]=s
    changes[cli/"tlc_goal_grammar.rs"]=Path(__file__).with_name("tlc_goal_grammar.rs").read_text()
    for path,text in changes.items():
        path.write_text(text,encoding="utf-8")
    print("Applied TLC grammar to",actual)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("source",type=Path)
    patch(p.parse_args().source)
