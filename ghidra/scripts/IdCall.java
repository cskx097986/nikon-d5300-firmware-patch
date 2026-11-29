// Places where a constant (for example a setting ID) is loaded and a call follows within 8 instructions. Run through ghidra/gq.
// args: OUT IMM       output: function, site, instruction, call target
// @category Nikon
import ghidra.app.script.GhidraScript;
import ghidra.program.model.listing.*;
import ghidra.program.model.scalar.Scalar;
import ghidra.program.model.address.Address;
import java.io.*;
public class IdCall extends GhidraScript {
  public void run() throws Exception {
    String[] a = getScriptArgs(); PrintWriter out = new PrintWriter(new FileWriter(a[0])); long imm = Long.decode(a[1]);
    Listing L = currentProgram.getListing();
    for (Instruction ins : L.getInstructions(true)) {
      String m = ins.getMnemonicString().toLowerCase();
      if (!(m.startsWith("mov") || m.startsWith("movs") || m.startsWith("movw"))) continue;
      boolean hit=false; for (Object x : ins.getOpObjects(1)) if (x instanceof Scalar && ((Scalar)x).getUnsignedValue()==imm) hit=true;
      if (!hit) continue;
      Instruction n = ins; for (int k=0;k<8 && n!=null;k++) { n = n.getNext(); if (n==null) break;
        String nm=n.getMnemonicString().toLowerCase();
        if (nm.startsWith("bl")) { Address[] fl=n.getFlows(); Function f=getFunctionContaining(ins.getAddress());
          out.println((f==null?"?":f.getEntryPoint().toString())+" "+ins.getAddress()+" "+ins+" -> "+nm+" "+(fl.length>0?fl[0]:"reg")); break; } }
    }
    out.close();
  }
}
