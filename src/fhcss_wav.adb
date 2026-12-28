with Ada.Streams; use Ada.Streams;
with Ada.Streams.Stream_IO; use Ada.Streams.Stream_IO;
with Ada.Unchecked_Deallocation;

package body Fhcss_Wav with SPARK_Mode => Off is
   procedure Free_Array is new Ada.Unchecked_Deallocation
     (Sample_Array, Sample_Access);

   procedure Free (Samples : in out Sample_Access) is
   begin
      Free_Array (Samples);
   end Free;

   function U16_LE (B0, B1 : Stream_Element) return Natural is
   begin
      return Natural (B0) + 256 * Natural (B1);
   end U16_LE;

   function U32_LE (B0, B1, B2, B3 : Stream_Element) return Natural is
   begin
      return Natural (B0) + 256 * Natural (B1)
        + 65536 * Natural (B2) + 16777216 * Natural (B3);
   end U32_LE;

   function Text_At (B : Stream_Element_Array; First : Stream_Element_Offset;
                     S : String) return Boolean is
   begin
      for I in S'Range loop
         if B (First + Stream_Element_Offset (I - S'First))
           /= Stream_Element (Character'Pos (S (I)))
         then
            return False;
         end if;
      end loop;
      return True;
   end Text_At;

   procedure Read_Exact (F : File_Type; Buf : out Stream_Element_Array) is
      Last : Stream_Element_Offset;
   begin
      Read (F, Buf, Last);
      if Last /= Buf'Last then
         raise Wav_Error with "unexpected end of WAV file";
      end if;
   end Read_Exact;

   procedure Skip (F : File_Type; Amount : Natural) is
      Pos : constant Count := Index (F);
   begin
      Set_Index (F, Positive_Count (Pos + Count (Amount)));
   end Skip;

   procedure Read_Wav (Path : String; Samples : out Sample_Access) is
      F          : File_Type;
      Hdr12      : Stream_Element_Array (0 .. 11);
      Chunk_Hdr  : Stream_Element_Array (0 .. 7);
      Fmt        : Stream_Element_Array (0 .. 39) := (others => 0);
      Format_Tag : Natural := 0;
      Channels   : Natural := 0;
      Rate       : Natural := 0;
      Bits       : Natural := 0;
      Found_Fmt  : Boolean := False;
      Data_Size  : Stream_Element_Offset := -1;
      Read_Count : Stream_Element_Offset;
      Take       : Natural;
      Chunk_Size : Natural;
   begin
      Samples := null;
      Open (F, In_File, Path);
      begin
         Read_Exact (F, Hdr12);
         if not Text_At (Hdr12, 0, "RIFF")
           or else not Text_At (Hdr12, 8, "WAVE")
         then
            raise Wav_Error with "not a RIFF/WAVE file";
         end if;

         while Data_Size < 0 loop
            if End_Of_File (F) then
               raise Wav_Error with "no data chunk in WAV file";
            end if;
            Read_Exact (F, Chunk_Hdr);
            Chunk_Size := U32_LE (Chunk_Hdr (4), Chunk_Hdr (5),
                                  Chunk_Hdr (6), Chunk_Hdr (7));
            if Text_At (Chunk_Hdr, 0, "fmt ") then
               Take := Natural'Min (Chunk_Size, Fmt'Length);
               Read (F, Fmt (0 .. Stream_Element_Offset (Take - 1)),
                     Read_Count);
               if Take < 16 then
                  raise Wav_Error with "fmt chunk too short";
               end if;
               Format_Tag := U16_LE (Fmt (0), Fmt (1));
               Channels := U16_LE (Fmt (2), Fmt (3));
               Rate := U32_LE (Fmt (4), Fmt (5), Fmt (6), Fmt (7));
               Bits := U16_LE (Fmt (14), Fmt (15));
               Found_Fmt := True;
               if Chunk_Size > Take then
                  Skip (F, Chunk_Size - Take + (Chunk_Size mod 2));
               elsif Chunk_Size mod 2 = 1 then
                  Skip (F, 1);
               end if;
            elsif Text_At (Chunk_Hdr, 0, "data") then
               Data_Size := Stream_Element_Offset (Chunk_Size);
            else
               Skip (F, Chunk_Size + (Chunk_Size mod 2));
            end if;
         end loop;

         if not Found_Fmt then
            raise Wav_Error with "missing fmt chunk";
         end if;
         if Format_Tag /= 1 or else Bits /= 16 then
            raise Wav_Error with "only 16-bit PCM WAV is supported";
         end if;
         if Rate /= 48_000 then
            raise Wav_Error with "only 48 kHz WAV is supported";
         end if;
         if Channels /= 1 then
            raise Wav_Error with "only mono WAV is supported";
         end if;
         if Data_Size <= 0 or else Data_Size mod 2 /= 0 then
            raise Wav_Error with "invalid data chunk size";
         end if;

         declare
            N   : constant Natural := Natural (Data_Size / 2);
            Raw : Stream_Element_Array (0 .. 131071);
            Remaining : Stream_Element_Offset := Data_Size;
            Pos : Natural := 0;
            Got : Stream_Element_Offset;
            V   : Integer;
         begin
            Samples := new Sample_Array (0 .. N - 1);
            while Remaining > 0 loop
               Take := Natural'Min (Raw'Length, Natural (Remaining));
               if Take mod 2 = 1 then
                  Take := Take - 1;
               end if;
               Read (F, Raw (0 .. Stream_Element_Offset (Take - 1)), Got);
               if Got /= Stream_Element_Offset (Take - 1) then
                  raise Wav_Error with "unexpected end of data chunk";
               end if;
               for J in 0 .. Take / 2 - 1 loop
                  V := Integer (Raw (Stream_Element_Offset (2 * J)))
                    + 256 * Integer
                      (Raw (Stream_Element_Offset (2 * J + 1)));
                  if V >= 32768 then
                     V := V - 65536;
                  end if;
                  Samples (Pos + J) := Float (V) / 32768.0;
               end loop;
               Pos := Pos + Take / 2;
               Remaining := Remaining - Stream_Element_Offset (Take);
            end loop;
         end;
         Close (F);
      exception
         when others =>
            if Is_Open (F) then
               Close (F);
            end if;
            raise;
      end;
   end Read_Wav;

   procedure Write_Wav (Path : String; Samples : Sample_Array) is
      F : File_Type;
      Header : Stream_Element_Array (0 .. 43) := (others => 0);
      Raw : Stream_Element_Array (0 .. 7999);
      Data_Size : constant Natural := Samples'Length * 2;

      procedure Put_Text (Off : Natural; S : String) is
      begin
         for I in S'Range loop
            Header (Stream_Element_Offset (Off + I - S'First)) :=
              Stream_Element (Character'Pos (S (I)));
         end loop;
      end Put_Text;

      procedure Put_U32 (Off : Natural; V : Natural) is
      begin
         Header (Stream_Element_Offset (Off)) :=
           Stream_Element (V mod 256);
         Header (Stream_Element_Offset (Off + 1)) :=
           Stream_Element ((V / 256) mod 256);
         Header (Stream_Element_Offset (Off + 2)) :=
           Stream_Element ((V / 65536) mod 256);
         Header (Stream_Element_Offset (Off + 3)) :=
           Stream_Element ((V / 16777216) mod 256);
      end Put_U32;

      Idx : Natural := 0;
      Cnt : Natural;
      R   : Float;
      V   : Integer;
   begin
      Put_Text (0, "RIFF");
      Put_U32 (4, 36 + Data_Size);
      Put_Text (8, "WAVE");
      Put_Text (12, "fmt ");
      Put_U32 (16, 16);
      Header (20) := 1;  --  PCM
      Header (21) := 0;
      Header (22) := 1;  --  mono
      Header (23) := 0;
      Put_U32 (24, 48_000);
      Put_U32 (28, 96_000);
      Header (32) := 2;
      Header (33) := 0;
      Header (34) := 16;
      Header (35) := 0;
      Put_Text (36, "data");
      Put_U32 (40, Data_Size);

      Create (F, Out_File, Path);
      begin
         Write (F, Header);
         while Idx < Samples'Length loop
            Cnt := Natural'Min (Raw'Length / 2, Samples'Length - Idx);
            for J in 0 .. Cnt - 1 loop
               R := Samples (Samples'First + Idx + J);
               if R > 1.0 then
                  R := 1.0;
               elsif R < -1.0 then
                  R := -1.0;
               end if;
               V := Integer (R * 32767.0);
               if V < 0 then
                  V := V + 65536;
               end if;
               Raw (Stream_Element_Offset (2 * J)) :=
                 Stream_Element (V mod 256);
               Raw (Stream_Element_Offset (2 * J + 1)) :=
                 Stream_Element ((V / 256) mod 256);
            end loop;
            Write (F, Raw (0 .. Stream_Element_Offset (2 * Cnt - 1)));
            Idx := Idx + Cnt;
         end loop;
         Close (F);
      exception
         when others =>
            if Is_Open (F) then
               Close (F);
            end if;
            raise;
      end;
   end Write_Wav;
end Fhcss_Wav;
