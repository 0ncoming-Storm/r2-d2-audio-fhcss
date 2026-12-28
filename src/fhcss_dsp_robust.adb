with Fhcss_Framing;
with Fhcss_Tables_Robust;

package body Fhcss_Dsp_Robust with SPARK_Mode is
   use Fhcss_Tables_Robust;

   Band_Bins : constant := (Robust_Bandwidth * Robust_Symbol_Samples) / Sample_Rate;
   Sub_Bins  : constant := Band_Bins / Symbol_Alphabet;
   Half_Bins : constant := Band_Bins / 2;

   function C_Sin (X : Float) return Unit_Float is
      R : constant Long_Float := C_Sin_D (Long_Float (X));
   begin
      return Unit_Float (R);
   end C_Sin;

   function C_Cos (X : Float) return Unit_Float is
      R : constant Long_Float := C_Cos_D (Long_Float (X));
   begin
      return Unit_Float (R);
   end C_Cos;

   function Reduce_Angle (Cycles : Float) return Float is
      K      : Integer;
      Frac   : Float;
      Result : Float;
   begin
      pragma Assert (Cycles >= -500.0 and Cycles <= 500.0);
      K := Integer (Cycles);
      pragma Assert (K >= -500 and K <= 500);
      Frac := Cycles - Float (K);
      pragma Assert (Frac >= -1500.0 and Frac <= 1500.0);
      Result := Two_Pi * Frac;
      pragma Assert (Result >= -10000.0 and Result <= 10000.0);
      return Result;
   end Reduce_Angle;

   procedure Synthesize_Symbol (C      : Channel_Index;
                                S      : Symbol_Value;
                                Down   : Boolean;
                                Buf    : in out Sample_Array;
                                Offset : Natural) is
      Fb : constant Float range 0.0 .. 20000.0 :=
        Float (Robust_Base_Frequency) + Float (Robust_Bandwidth) * Float (C);
      Fs : constant Float range 0.0 .. 1875.0 :=
        Float (Robust_Bandwidth) / Float (Symbol_Alphabet) * Float (S);
      Tw : constant Float range 0.0 .. 0.064 :=
        0.064 * (1.0 - Float (S) / Float (Symbol_Alphabet));
      B  : constant Float := Float (Robust_Bandwidth);
      Mu : constant Float :=
        Float (Robust_Bandwidth * Sample_Rate) / Float (Robust_Symbol_Samples);
      T      : Float := 0.0;
      T2     : Float := 0.0;
      FbT    : Float range 0.0 .. 300.0 := 0.0;
      FsT    : Float range 0.0 .. 40.0 := 0.0;
      BT     : Float range 0.0 .. 40.0 := 0.0;
      BTw    : Float range 0.0 .. 40.0 := 0.0;
      HalfMuT2 : Float range 0.0 .. 20.0 := 0.0;
      S1     : Float range 0.0 .. 350.0 := 0.0;
      S2     : Float range 0.0 .. 400.0 := 0.0;
      S3     : Float range -450.0 .. 450.0 := 0.0;
      Cycles : Float range -500.0 .. 500.0 := 0.0;
      Angle  : Float;
   begin
      for N in 0 .. Robust_Symbol_Samples - 1 loop
         pragma Loop_Invariant
           (T >= 0.0 and T <= 0.064
            and T2 >= 0.0 and T2 <= 0.0042);
         T := Float (N) / Float (Sample_Rate);
         pragma Assert (T >= 0.0 and T <= 0.064);
         T2 := T * T;
         pragma Assert (T2 >= 0.0 and T2 <= 0.0042);
         FbT := Fb * T;
         BT := B * T;
         HalfMuT2 := 0.5 * Mu * T2;
         if Down then
            S1 := FbT + BT;
            Cycles := S1 - HalfMuT2;
         elsif T > Tw then
            --  Wrapped up-chirp: subtract B*(T - Tw).
            BTw := B * Tw;
            FsT := Fs * T;
            S1 := FbT + FsT;
            S2 := S1 + HalfMuT2;
            S3 := S2 - BT + BTw;
            Cycles := S3;
         else
            FsT := Fs * T;
            S1 := FbT + FsT;
            S2 := S1 + HalfMuT2;
            Cycles := S2;
         end if;
         pragma Assert (Cycles >= -500.0 and Cycles <= 500.0);
         Angle := Reduce_Angle (Cycles);
         Buf (Offset + N) :=
           Signal_Amplitude * Window (N) * C_Cos (Angle);
      end loop;
   end Synthesize_Symbol;

   procedure Synthesize_Frame (Frame : Frame_Plan;
                               Count : Frame_Count;
                               Buf   : in out Sample_Array) is
   begin
      for K in 0 .. Count - 1 loop
         Synthesize_Symbol (Frame (K).Channel, Frame (K).Value,
                            Frame (K).Down, Buf, K * Robust_Symbol_Samples);
      end loop;
   end Synthesize_Frame;

   function Template_Re (Down : Boolean; I : Natural) return Float
     with Pre => I < Robust_Symbol_Samples,
          Post => Template_Re'Result >= -1.0 and Template_Re'Result <= 1.0
   is
      R : Float range -1.0 .. 1.0;
   begin
      if Down then
         R := Down_Re (I);
      else
         R := Up_Re (I);
      end if;
      return R;
   end Template_Re;

   function Template_Im (Down : Boolean; I : Natural) return Float
     with Pre => I < Robust_Symbol_Samples,
          Post => Template_Im'Result >= -1.0 and Template_Im'Result <= 1.0
   is
      R : Float range -1.0 .. 1.0;
   begin
      if Down then
         R := Down_Im (I);
      else
         R := Up_Im (I);
      end if;
      return R;
   end Template_Im;

   function Prod2 (X : Sample; T : Float) return Float
     with Pre => T >= -1.0 and T <= 1.0,
          Post => Prod2'Result >= -2.05 and Prod2'Result <= 2.05
   is
      R : Float;
   begin
      R := X * T;
      return R;
   end Prod2;

   function Mul21 (A : Float; B : Float) return Float
     with Pre => A >= -2.05 and A <= 2.05
                 and B >= -1.0 and B <= 1.0,
          Post => Mul21'Result >= -2.1 and Mul21'Result <= 2.1
   is
      R : Float;
   begin
      R := A * B;
      return R;
   end Mul21;

   function SquareBounded (V : Float) return Float
     with Pre => V >= -2.2 and V <= 2.2,
          Post => SquareBounded'Result >= 0.0
                  and SquareBounded'Result <= 5.0
   is
      R : Float;
   begin
      R := V * V;
      return R;
   end SquareBounded;

   function Corr_Real (X     : Sample_Array;
                       Start : Natural;
                       Down  : Boolean) return Float
     with Pre => X'First = 0
                 and then X'Last >= Robust_Symbol_Samples - 1
                 and then Start <= X'Last - (Robust_Symbol_Samples - 1),
          Post => Corr_Real'Result >= -12288.0
                  and Corr_Real'Result <= 12288.0
   is
      R    : Float := 0.0;
      Term : Float range -2.2 .. 2.2;
   begin
      for N in 0 .. Robust_Symbol_Samples - 1 loop
         pragma Loop_Invariant
           (R >= -4.0 * Float (N) and R <= 4.0 * Float (N));
         Term := Prod2 (X (Start + N), Template_Re (Down, N));
         R := R + Term;
      end loop;
      pragma Assert (R >= -12288.0 and R <= 12288.0);
      return R;
   end Corr_Real;

   function Corr_Imag (X     : Sample_Array;
                       Start : Natural;
                       Down  : Boolean) return Float
     with Pre => X'First = 0
                 and then X'Last >= Robust_Symbol_Samples - 1
                 and then Start <= X'Last - (Robust_Symbol_Samples - 1),
          Post => Corr_Imag'Result >= -12288.0
                  and Corr_Imag'Result <= 12288.0
   is
      R    : Float := 0.0;
      Term : Float range -2.2 .. 2.2;
   begin
      for N in 0 .. Robust_Symbol_Samples - 1 loop
         pragma Loop_Invariant
           (R >= -4.0 * Float (N) and R <= 4.0 * Float (N));
         Term := Prod2 (X (Start + N), Template_Im (Down, N));
         R := R + Term;
      end loop;
      pragma Assert (R >= -12288.0 and R <= 12288.0);
      return R;
   end Corr_Imag;

   function Corr_Energy (X : Sample_Array; Start : Natural) return Float
     with Pre => X'First = 0
                 and then X'Last >= Robust_Symbol_Samples - 1
                 and then Start <= X'Last - (Robust_Symbol_Samples - 1),
          Post => Corr_Energy'Result >= 0.0
                  and Corr_Energy'Result <= 24576.0
   is
      E   : Float := 0.0;
      V   : Float range -2.05 .. 2.05;
      VSq : Float range 0.0 .. 5.0;
   begin
      for N in 0 .. Robust_Symbol_Samples - 1 loop
         pragma Loop_Invariant (E >= 0.0 and E <= 8.0 * Float (N));
         V := Prod2 (X (Start + N), Window (N));
         VSq := SquareBounded (V);
         E := E + VSq;
      end loop;
      pragma Assert (E >= 0.0 and E <= 24576.0);
      return E;
   end Corr_Energy;

   function Corr_Metric (X     : Sample_Array;
                         Start : Natural;
                         Down  : Boolean) return Float is
      Re     : constant Float := Corr_Real (X, Start, Down);
      Im     : constant Float := Corr_Imag (X, Start, Down);
      Energy : constant Float := Corr_Energy (X, Start);
      Denom  : Float;
   begin
      Denom := Energy * Template_Energy;
      if Energy <= 1.0E-12 or Denom <= 1.0E-20 then
         return 0.0;
      end if;
      declare
         Num : constant Float := Re * Re + Im * Im;
      begin
         pragma Assert (Num >= 0.0 and Num <= 3.1E8);
         if Num <= 0.0 then
            return 0.0;
         end if;
         return Num / Denom;
      end;
   end Corr_Metric;

   function Prod4 (Z : Complex_Component; T : Float) return Float
     with Pre => T >= -1.0 and T <= 1.0,
          Post => Prod4'Result >= -4.6 and Prod4'Result <= 4.6
   is
      R : Float;
   begin
      R := Z * T;
      return R;
   end Prod4;

   function SquareDft (V : Float) return Float
     with Pre => V >= -36864.0 and V <= 36864.0,
          Post => SquareDft'Result >= 0.0
                  and SquareDft'Result <= 1.4E9
   is
      R : Float;
   begin
      R := V * V;
      return R;
   end SquareDft;

   function Dft_Real (Z : Complex_Array; Jm : Natural) return Float
     with Pre => Z'First = 0
                 and then Z'Last >= Robust_Symbol_Samples - 1
                 and then Jm < Robust_Symbol_Samples,
          Post => Dft_Real'Result >= -36864.0
                  and Dft_Real'Result <= 36864.0
   is
      R     : Float := 0.0;
      Idx   : Natural;
      Cre   : Float range -1.0 .. 1.0;
      S     : Float range -1.0 .. 1.0;
      TermA : Float range -4.6 .. 4.6;
      TermB : Float range -4.6 .. 4.6;
   begin
      for N in 0 .. Robust_Symbol_Samples - 1 loop
         pragma Loop_Invariant
           (R >= -12.0 * Float (N) and R <= 12.0 * Float (N));
         Idx := (Jm * N) mod Robust_Symbol_Samples;
         Cre := Trig_Cos (Idx);
         S := Trig_Sin (Idx);
         TermA := Prod4 (Z (N).Re, Cre);
         TermB := Prod4 (Z (N).Im, S);
         R := R + TermA;
         R := R + TermB;
      end loop;
      pragma Assert (R >= -36864.0 and R <= 36864.0);
      return R;
   end Dft_Real;

   function Dft_Imag (Z : Complex_Array; Jm : Natural) return Float
     with Pre => Z'First = 0
                 and then Z'Last >= Robust_Symbol_Samples - 1
                 and then Jm < Robust_Symbol_Samples,
          Post => Dft_Imag'Result >= -36864.0
                  and Dft_Imag'Result <= 36864.0
   is
      R     : Float := 0.0;
      Idx   : Natural;
      Cre   : Float range -1.0 .. 1.0;
      Cim   : Float range -1.0 .. 1.0;
      TermA : Float range -4.6 .. 4.6;
      TermB : Float range -4.6 .. 4.6;
   begin
      for N in 0 .. Robust_Symbol_Samples - 1 loop
         pragma Loop_Invariant
           (R >= -12.0 * Float (N) and R <= 12.0 * Float (N));
         Idx := (Jm * N) mod Robust_Symbol_Samples;
         Cim := -Trig_Sin (Idx);
         Cre := Trig_Cos (Idx);
         TermA := Prod4 (Z (N).Re, Cim);
         TermB := Prod4 (Z (N).Im, Cre);
         R := R + TermA;
         R := R + TermB;
      end loop;
      pragma Assert (R >= -36864.0 and R <= 36864.0);
      return R;
   end Dft_Imag;

   function Dft_Power (Z : Complex_Array; Jm : Natural) return Float
     with Pre => Z'First = 0
                 and then Z'Last >= Robust_Symbol_Samples - 1
                 and then Jm < Robust_Symbol_Samples,
          Post => Dft_Power'Result >= 0.0 and Dft_Power'Result <= 2.8E9
   is
      Zre : constant Float := Dft_Real (Z, Jm);
      Zim : constant Float := Dft_Imag (Z, Jm);
      Sq1 : constant Float := SquareDft (Zre);
      Sq2 : constant Float := SquareDft (Zim);
   begin
      return Sq1 + Sq2;
   end Dft_Power;

   procedure Demodulate (X           : Sample_Array;
                         Start       : Natural;
                         C           : Channel_Index;
                         Data_Nibble : out Nibble;
                         Snr_Ratio   : out Float) is
      Z          : Complex_Array (0 .. Robust_Symbol_Samples - 1) :=
        (others => (Re => 0.0, Im => 0.0));
      Idx        : Natural;
      Jm         : Natural;
      J          : Integer;
      Power      : Float range 0.0 .. 2.8E9 := 0.0;
      Total      : Float := 0.0;
      Best_Power : Float := -1.0;
      Ratio      : Float;
      Best_Bin   : Natural range 0 .. Band_Bins - 1 := 0;
      S_Nib      : Nibble;
   begin
      for N in 0 .. Robust_Symbol_Samples - 1 loop
         Idx := (Natural (C) * N * Band_Bins) mod Robust_Symbol_Samples;
         declare
            Cre : Float range -1.0 .. 1.0;
            Cim : Float range -1.0 .. 1.0;
            Xr : Float range -2.05 .. 2.05;
            Xi : Float range -2.05 .. 2.05;
            P1 : Float range -2.1 .. 2.1;
            P2 : Float range -2.1 .. 2.1;
            P3 : Float range -2.1 .. 2.1;
            P4 : Float range -2.1 .. 2.1;
         begin
            Cre := Trig_Cos (Idx);
            Cim := -Trig_Sin (Idx);
            Xr := Prod2 (X (Start + N), Up_Re (N));
            Xi := Prod2 (X (Start + N), Up_Im (N));
            P1 := Mul21 (Xr, Cre);
            P2 := Mul21 (Xi, Cim);
            P3 := Mul21 (Xr, Cim);
            P4 := Mul21 (Xi, Cre);
            Z (N).Re := P1 - P2;
            Z (N).Im := P3 + P4;
         end;
      end loop;

      for K in 0 .. Band_Bins - 1 loop
         pragma Loop_Invariant
           (Total >= 0.0 and Total <= 2.81E9 * Float (K)
            and Best_Power >= -1.0 and Best_Power <= Total);
         J := K - Half_Bins;
         if J >= 0 then
            Jm := J;
         else
            Jm := J + Robust_Symbol_Samples;
         end if;
         pragma Assert (Jm < Robust_Symbol_Samples);
         Power := Dft_Power (Z, Jm);
         Total := Total + Power;
         if Power > Best_Power then
            Best_Power := Power;
            Best_Bin := K;
         end if;
      end loop;

      pragma Assert
        (Total >= 0.0 and Total <= 9.0E10
         and Best_Power >= -1.0 and Best_Power <= Total);
      if Best_Power <= 1.0E-9 then
         Ratio := 0.0;
      elsif Total - Best_Power > 1.0E-9 then
         Ratio := Best_Power / (Total - Best_Power);
      else
         Ratio := 1.0E6;
      end if;
      if Ratio > 1.0E6 then
         Ratio := 1.0E6;
      end if;
      if Ratio < 0.0 then
         Ratio := 0.0;
      end if;
      pragma Assert (Ratio >= 0.0 and Ratio <= 1.0E6);
      Snr_Ratio := Ratio;

      S_Nib := Nibble ((Best_Bin / Sub_Bins + Symbol_Alphabet / 2)
                       mod Symbol_Alphabet);
      Data_Nibble := Fhcss_Framing.Gray_Inverse (S_Nib);
   end Demodulate;

   function Sync_Score (X : Sample_Array; P : Natural) return Float
     with Pre => X'First = 0
                 and then X'Last >= 6 * Robust_Symbol_Samples + 24 - 1
                 and then P <= X'Last - (6 * Robust_Symbol_Samples - 1),
          Post => Sync_Score'Result >= 0.0 and Sync_Score'Result <= 2.0E28
   is
      Sum : Float := 0.0;
      T   : Float;
   begin
      for K in 0 .. 5 loop
         pragma Loop_Invariant
           (Sum >= 0.0 and Sum <= 3.0E27 * Float (K));
         T := Corr_Metric (X, P + K * Robust_Symbol_Samples, False);
         Sum := Sum + T;
      end loop;
      pragma Assert (Sum >= 0.0 and Sum <= 2.0E28);
      return Sum;
   end Sync_Score;

   function Refine_Sync (X     : Sample_Array;
                         Start : Natural) return Natural is
      Best_Pos   : Natural := Start;
      Best_Score : Float := -1.0;
      P          : Integer;
      Sum        : Float;
   begin
      for D in -24 .. 24 loop
         pragma Loop_Invariant
           (Best_Pos <= Start + 24
            and (if Start >= 24 then Best_Pos >= Start - 24
                 else Best_Pos >= 0));
         P := Integer (Start) + D;
         if P >= 0
           and then P <= Integer (X'Last) - (6 * Robust_Symbol_Samples - 1)
         then
            Sum := Sync_Score (X, Natural (P));
            if Sum > Best_Score then
               Best_Score := Sum;
               Best_Pos := Natural (P);
            end if;
         end if;
      end loop;
      return Best_Pos;
   end Refine_Sync;
end Fhcss_Dsp_Robust;
