with Interfaces;
use type Interfaces.Unsigned_8;

package body Fhcss_RS with SPARK_Mode is
   --  Generator polynomial coefficients, little endian x^0 .. x^32,
   --  roots alpha^1 .. alpha^32 over GF(256), primitive poly 0x11D.
   Gen : constant Byte_Array (0 .. RS_Parity) :=
     (0  => 45,  1  => 216, 2  => 239, 3  => 24,  4  => 253,
      5  => 104, 6  => 27,  7  => 40,  8  => 107, 9  => 50,
      10 => 163, 11 => 210, 12 => 227, 13 => 134, 14 => 224,
      15 => 158, 16 => 119, 17 => 13,  18 => 158, 19 => 1,
      20 => 238, 21 => 164, 22 => 82,  23 => 43,  24 => 15,
      25 => 232, 26 => 246, 27 => 142, 28 => 50,  29 => 189,
      30 => 29,  31 => 232, 32 => 1);

   function C_GF_Mul (A, B : Byte) return Byte
     with Import, Convention => C, External_Name => "fhcss_gf_mul";

   function C_GF_Inv (A : Byte) return Byte
     with Import, Convention => C, External_Name => "fhcss_gf_inv";

   function C_GF_Alpha (E : Integer) return Byte
     with Import, Convention => C, External_Name => "fhcss_gf_alpha";

   procedure Encode (Data   : Byte_Array;
                     Parity : out Byte_Array) is
      Reg     : Byte_Array (0 .. RS_Parity - 1) := (others => 0);
      New_Reg : Byte_Array (0 .. RS_Parity - 1) := (others => 0);
      Top     : Byte;
   begin
      Parity := (others => 0);
      for D in 0 .. Data'Length - 1 loop
         Top := Data (D) xor Reg (RS_Parity - 1);
         New_Reg (0) := C_GF_Mul (Top, Gen (0));
         for J in 1 .. RS_Parity - 1 loop
            New_Reg (J) := Reg (J - 1) xor C_GF_Mul (Top, Gen (J));
         end loop;
         Reg := New_Reg;
      end loop;
      for J in 0 .. RS_Parity - 1 loop
         Parity (J) := Reg (RS_Parity - 1 - J);
      end loop;
   end Encode;

   procedure Decode (Codeword  : in out Byte_Array;
                     Data_Len  : Natural;
                     Corrected : out Natural;
                     Valid     : out Boolean) is
      N         : constant Natural := Data_Len + RS_Parity;
      S         : Byte_Array (0 .. RS_Parity) := (others => 0);
      C         : Byte_Array (0 .. RS_Parity) := (others => 0);
      B         : Byte_Array (0 .. RS_Parity) := (others => 0);
      Tmp_C     : Byte_Array (0 .. RS_Parity) := (others => 0);
      Omega     : Byte_Array (0 .. RS_Parity - 1) := (others => 0);
      Cder      : Byte_Array (0 .. RS_Parity - 1) := (others => 0);
      Positions : array (0 .. RS_Max_Errors - 1) of Natural :=
        (others => 0);
      L         : Natural range 0 .. RS_Parity := 0;
      M_Shift   : Natural range 1 .. RS_Parity + 1 := 1;
      B_Val     : Byte := 1;
      D         : Byte;
      Coef      : Byte;
      All_Zero  : Boolean := True;
      Count     : Natural range 0 .. RS_Max_Errors := 0;
   begin
      Corrected := 0;
      Valid := False;
      pragma Assert (N - 1 <= Codeword'Last);

      --  Syndromes S(1 .. RS_Parity) = Codeword(alpha^i).
      for I in 1 .. RS_Parity loop
         declare
            Acc  : Byte := 0;
            Root : constant Byte := C_GF_Alpha (I);
         begin
            for J in 0 .. N - 1 loop
               Acc := C_GF_Mul (Acc, Root) xor Codeword (J);
            end loop;
            S (I) := Acc;
            if Acc /= 0 then
               All_Zero := False;
            end if;
         end;
      end loop;

      if All_Zero then
         Valid := True;
         return;
      end if;

      --  Berlekamp-Massey error locator polynomial.
      C (0) := 1;
      B (0) := 1;
      for Iter in 1 .. RS_Parity loop
         pragma Loop_Invariant (L <= Iter);
         D := S (Iter);
         for I in 1 .. L loop
            D := D xor C_GF_Mul (C (I), S (Iter - I));
         end loop;
         if D = 0 then
            if M_Shift <= RS_Parity then
               M_Shift := M_Shift + 1;
            end if;
         elsif 2 * L <= Iter - 1 then
            Coef := C_GF_Mul (D, C_GF_Inv (B_Val));
            for I in 0 .. RS_Parity loop
               Tmp_C (I) := C (I);
            end loop;
            if M_Shift <= RS_Parity then
               for I in 0 .. RS_Parity - M_Shift loop
                  C (I + M_Shift) :=
                    C (I + M_Shift) xor C_GF_Mul (Coef, B (I));
               end loop;
            end if;
            L := Iter - L;
            for I in 0 .. RS_Parity loop
               B (I) := Tmp_C (I);
            end loop;
            B_Val := D;
            M_Shift := 1;
         else
            Coef := C_GF_Mul (D, C_GF_Inv (B_Val));
            if M_Shift <= RS_Parity then
               for I in 0 .. RS_Parity - M_Shift loop
                  C (I + M_Shift) :=
                    C (I + M_Shift) xor C_GF_Mul (Coef, B (I));
               end loop;
            end if;
            if M_Shift <= RS_Parity then
               M_Shift := M_Shift + 1;
            end if;
         end if;
      end loop;

      if L > RS_Max_Errors then
         return;
      end if;

      --  Chien search for roots of the error locator.
      for Pos in 0 .. N - 1 loop
         declare
            Expn : constant Natural := N - 1 - Pos;
            X    : constant Byte := C_GF_Alpha (Integer (Expn));
            Xi   : constant Byte := C_GF_Inv (X);
            Val  : Byte := 0;
            Pw   : Byte := 1;
         begin
            for I in 0 .. L loop
               Val := Val xor C_GF_Mul (C (I), Pw);
               Pw := C_GF_Mul (Pw, Xi);
            end loop;
            if Val = 0 then
               if Count < RS_Max_Errors then
                  Positions (Count) := Pos;
                  Count := Count + 1;
               end if;
            end if;
         end;
      end loop;

      if Count /= L then
         return;
      end if;

      --  Error evaluator Omega = S(x) * C(x) mod x^RS_Parity.
      for I in 0 .. RS_Parity - 1 loop
         declare
            Acc : Byte := 0;
         begin
            for J in 0 .. I loop
               Acc := Acc xor C_GF_Mul (S (J + 1), C (I - J));
            end loop;
            Omega (I) := Acc;
         end;
      end loop;

      --  Formal derivative of the locator polynomial.
      for I in 0 .. RS_Parity - 1 loop
         Cder (I) := 0;
      end loop;
      for I in 1 .. L loop
         if I mod 2 = 1 then
            Cder (I - 1) := C (I);
         end if;
      end loop;

      --  Forney error magnitudes.
      if Count > 0 then
         for K in 0 .. Count - 1 loop
            declare
               Pos : constant Natural := Positions (K);
            begin
               if Pos < N then
                  declare
                     Expn : constant Natural := N - 1 - Pos;
                     X    : constant Byte := C_GF_Alpha (Integer (Expn));
                     Xi   : constant Byte := C_GF_Inv (X);
                     Num  : Byte := 0;
                     Den  : Byte := 0;
                     Pw   : Byte := 1;
                  begin
                     for I in 0 .. RS_Parity - 1 loop
                        Num := Num xor C_GF_Mul (Omega (I), Pw);
                        Pw := C_GF_Mul (Pw, Xi);
                     end loop;
                     Pw := 1;
                     for I in 0 .. RS_Parity - 1 loop
                        Den := Den xor C_GF_Mul (Cder (I), Pw);
                        Pw := C_GF_Mul (Pw, Xi);
                     end loop;
                     if Den = 0 then
                        return;
                     end if;
                     Codeword (Pos) :=
                       Codeword (Pos) xor C_GF_Mul (Num, C_GF_Inv (Den));
                  end;
               else
                  return;
               end if;
            end;
         end loop;
      end if;

      --  Verify that all syndromes are zero after correction.
      for I in 1 .. RS_Parity loop
         declare
            Acc  : Byte := 0;
            Root : constant Byte := C_GF_Alpha (I);
         begin
            for J in 0 .. N - 1 loop
               Acc := C_GF_Mul (Acc, Root) xor Codeword (J);
            end loop;
            if Acc /= 0 then
               return;
            end if;
         end;
      end loop;

      Corrected := Count;
      Valid := True;
   end Decode;
end Fhcss_RS;
