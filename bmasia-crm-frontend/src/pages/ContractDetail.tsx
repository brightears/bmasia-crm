import React, { useState } from 'react';
import { useParams } from 'react-router-dom';
import { Alert } from '@mui/material';
import { Contract } from '../types';
import ContractDetail from '../components/ContractDetail';
import ContractForm from '../components/ContractForm';

/** The contract record page: /contracts/:id. The component below loads the contract (once). */
const ContractDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();

  // The contract as the component loaded it, handed over when Edit is clicked, and only then: a save or a change of
  // status that ends late must not fill the form again that is open by now.
  const [contract, setContract] = useState<Contract | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  // Bumped after an edit so the page reloads the saved contract.
  const [version, setVersion] = useState(0);

  // A save that failed after its form was closed.
  const [problem, setProblem] = useState('');

  const handleEdit = (loaded: Contract) => {
    setContract(loaded);
    setFormOpen(true);
  };

  const reload = () => setVersion((v) => v + 1);

  return (
    <>
      {problem && <Alert severity="warning" sx={{ mb: 2 }} onClose={() => setProblem('')}>{problem}</Alert>}
      <ContractDetail
        key={`${id}-${version}`}
        variant="page"
        open={true}
        onClose={() => {}}
        onEdit={handleEdit}
        contractId={id || null}
      />

      {/* Contract Form */}
      {contract && (
        <ContractForm
          open={formOpen}
          onClose={() => setFormOpen(false)}
          onSave={reload}
          contract={contract}
          mode="edit"
          onLateProblem={setProblem}
          onMaybeSaved={reload}
        />
      )}
    </>
  );
};

export default ContractDetailPage;
